from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import stat
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, NoReturn, cast

import pytest

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    ProviderExecutionRequest,
    ProviderIdentity,
    RunScope,
)
from agent_harness.contracts.snapshot_digest import snapshot_sha256
from agent_harness.core.command_sandbox import CommandResult, CommandSpec
from agent_harness.core.developer_tools import (
    DeveloperToolError,
    DeveloperToolPolicy,
    DeveloperTools,
)
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.base import LiveActionDecision
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.state.developer_tool_bindings import (
    DeveloperToolAuthorization,
    DeveloperToolBindingConflict,
    DeveloperToolBindings,
)
from agent_harness.state.invocations import (
    LiveActionEntry,
    ProviderInvocationPlan,
    ProviderInvocationRecord,
)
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
from agent_harness.state.tasks import unknown_outcome_action_ids

NOW = datetime(2026, 11, 5, 12, tzinfo=UTC)


class MemoryJournal:
    def __init__(self, *, fail_intent: bool = False) -> None:
        self.entries: list[LiveActionEntry] = []
        self.fail_intent = fail_intent
        self.decision_calls = 0

    async def get_live_actions(self) -> tuple[LiveActionEntry, ...]:
        return tuple(self.entries)

    async def record_intent(self, intent: ActionIntent) -> None:
        if self.fail_intent:
            raise RuntimeError("synthetic journal failure")
        self.entries.append(
            LiveActionEntry(
                sequence=len(self.entries) + 1,
                kind="INTENT",
                intent=intent,
                recorded_at=NOW,
            )
        )

    async def record_decision(self, intent: ActionIntent, decision: LiveActionDecision) -> None:
        self.decision_calls += 1
        raise AssertionError("mediated actions must not use provider wire decisions")


class ConcurrentJournal(MemoryJournal):
    def __init__(self) -> None:
        super().__init__()
        self.read_count = 0
        self.both_read = asyncio.Event()

    async def get_live_actions(self) -> tuple[LiveActionEntry, ...]:
        self.read_count += 1
        if self.read_count == 2:
            self.both_read.set()
        await self.both_read.wait()
        return tuple(self.entries)

    async def record_intent(self, intent: ActionIntent) -> None:
        if any(entry.intent.action_id == intent.action_id for entry in self.entries):
            return
        await super().record_intent(intent)


class FakeCommandRunner:
    def __init__(
        self,
        *,
        mutate_snapshot: bool = False,
        exit_code: int = 0,
        stdout: bytes = b"ok",
        stderr: bytes = b"",
        timed_out: bool = False,
        contained: bool = True,
    ) -> None:
        self.roots: list[Path] = []
        self.mutate_snapshot = mutate_snapshot
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.timed_out = timed_out
        self.contained = contained

    async def run(self, command_id: str, input_directory: Path) -> CommandResult:
        assert command_id == "test.run"
        self.roots.append(input_directory)
        assert input_directory.is_dir()
        assert not (input_directory / ".env").exists()
        assert (input_directory / "src" / "main.py").read_bytes() == b"print('ok')"
        if self.mutate_snapshot:
            (input_directory / "src" / "main.py").write_bytes(b"command mutation")
        return CommandResult(
            command_id=command_id,
            exit_code=self.exit_code,
            stdout=self.stdout,
            stderr=self.stderr,
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=self.timed_out,
            contained=self.contained,
        )


class MemoryPolicyGrantReader:
    def __init__(self) -> None:
        self.digests: dict[tuple[str, str], str] = {}
        self.on_read: Callable[[], None] | None = None

    def set_policy(self, policy: DeveloperToolPolicy) -> None:
        self.digests[(policy.project_id, policy.snapshot_id)] = policy.sha256

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        if self.on_read is not None:
            callback, self.on_read = self.on_read, None
            callback()
        return self.digests.get((project_id, snapshot_id))


class BlockingMemoryPolicyGrantReader(MemoryPolicyGrantReader):
    def __init__(self) -> None:
        super().__init__()
        self.blocked = False
        self.read_started = threading.Event()
        self.release_read = threading.Event()

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        if self.blocked:
            self.read_started.set()
            self.release_read.wait(timeout=5)
        return super().current_policy_sha256(project_id, snapshot_id)


class RevokingCatalog:
    def __init__(self, catalog: ReadOnlyDeveloperCatalog) -> None:
        self.catalog = catalog
        self.reads = 0

    def get_role(self, role_id: str, revision: int) -> StoredRole | None:
        return self.catalog.get_role(role_id, revision)

    def get_live_restrictions(
        self, role_id: str, revision: int, profile_id: str
    ) -> LiveRestrictions:
        self.reads += 1
        restrictions = self.catalog.get_live_restrictions(role_id, revision, profile_id)
        if self.reads >= 4:
            return restrictions.model_copy(
                update={"permits_attempt": False, "profile_enabled": False}
            )
        return restrictions

    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
        return self.catalog.get_provenance(project_id, snapshot_id)

    def verify_provenance(self, provenance: SnapshotProvenance) -> None:
        self.catalog.verify_provenance(provenance)


class ReadOnlyDeveloperCatalog:
    def __init__(self, snapshot: ConfigurationSnapshot) -> None:
        self._snapshot = snapshot
        self.agent_status: Literal["PRODUCT", "TEST_ONLY"] = "PRODUCT"
        self.snapshot_approval = RoleApproval(
            role_id=DEVELOPER_ROLE_ID,
            role_revision=1,
            sequence=1,
            actor="offline.fixture",
            approved_at=NOW,
        )
        self.current_approval: RoleApproval | None = self.snapshot_approval
        self.current_restriction_approval: RoleApproval | None = self.snapshot_approval
        self._provenance = SnapshotProvenance(
            project_id=snapshot.project.project_id,
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot_sha256(snapshot),
            recorded_at=snapshot.created_at,
            roles=(
                ProvenanceRole(
                    role_id=DEVELOPER_ROLE_ID,
                    role_revision=1,
                    status="PRODUCT",
                    approval=self.snapshot_approval,
                ),
            ),
            agents=(
                ProvenanceAgent(
                    agent_id="agent.dev",
                    agent_revision=1,
                    role_id=DEVELOPER_ROLE_ID,
                    role_revision=1,
                    profile_id="profile.dev",
                    status=self.agent_status,
                ),
            ),
        )

    def get_role(self, role_id: str, revision: int) -> StoredRole | None:
        if role_id != DEVELOPER_ROLE_ID or revision != 1:
            return None
        return StoredRole(
            definition=CatalogRole(role=developer_role(), status="PRODUCT"),
            approval=self.current_approval,
            approval_event_count=max(1, self.current_approval.sequence)
            if self.current_approval is not None
            else 1,
        )

    def get_live_restrictions(
        self, role_id: str, revision: int, profile_id: str
    ) -> LiveRestrictions:
        present = role_id == DEVELOPER_ROLE_ID and revision == 1
        profile_present = profile_id == "profile.dev"
        return LiveRestrictions(
            role_id=role_id,
            role_revision=revision,
            profile_id=profile_id,
            profile_present=profile_present,
            profile_enabled=profile_present,
            allow_credit_use=False,
            role_present=present,
            role_status="PRODUCT" if present else None,
            role_approval=self.current_restriction_approval if present else None,
            test_only_opt_in=False,
            permits_attempt=present and profile_present and self.current_approval is not None,
            reasons=(),
        )

    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
        if (project_id, snapshot_id) != (
            self._provenance.project_id,
            self._provenance.snapshot_id,
        ):
            return None
        return self._provenance

    def verify_provenance(self, provenance: SnapshotProvenance) -> None:
        if provenance != self._provenance:
            raise ProvenanceClaimInvalid("synthetic provenance does not match the saved fact")
        if (
            provenance.roles[0].approval != self.snapshot_approval
            or provenance.agents[0].status != self.agent_status
        ):
            raise ProvenanceClaimInvalid("synthetic provenance claims differ from catalog facts")

    def set_agent_status(self, status: Literal["PRODUCT", "TEST_ONLY"]) -> None:
        self.agent_status = status
        self._provenance = self._provenance.model_copy(
            update={
                "agents": tuple(
                    agent.model_copy(update={"status": status}) for agent in self._provenance.agents
                )
            }
        )


def fixture(
    tmp_path: Path,
    *,
    file_policy: WorkspaceFilePolicy | None = None,
    commands: tuple[CommandSpec, ...] = (),
    journal: MemoryJournal | None = None,
    revoke_after_decision: bool = False,
    command_runner: FakeCommandRunner | None = None,
    grant_reader: MemoryPolicyGrantReader | None = None,
    expected_binding_root_identity: tuple[int, int, int, int] | None = None,
    pin_binding_root: bool = False,
    read_only: bool = False,
) -> tuple[DeveloperTools, Path, DeveloperToolPolicy, MemoryJournal, ProductCatalog]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir(mode=0o700)
    workspace.chmod(0o700)
    (workspace / "src").mkdir(mode=0o755)
    (workspace / "src" / "main.py").write_bytes(b"print('ok')")
    (workspace / ".env").write_bytes(b"never exposed")
    bindings_root = tmp_path / "bindings"
    bindings_root.mkdir(mode=0o700)
    bindings_root.chmod(0o700)
    if pin_binding_root and expected_binding_root_identity is None:
        info = bindings_root.stat()
        expected_binding_root_identity = (
            info.st_dev,
            info.st_ino,
            info.st_uid,
            stat.S_IMODE(info.st_mode),
        )

    provider_id = "provider.codex"
    profile = AccountProfile(
        profile_id="profile.dev", revision=1, name="Developer Profile", provider_id=provider_id
    )
    agent = AgentDefinition(
        agent_id="agent.dev",
        revision=1,
        name="Developer Agent",
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        provider_id=provider_id,
        profile_id=profile.profile_id,
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.dev",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.dev", revision=1, text="Explicit test instructions"
        ),
        project=ProjectDefinition(
            project_id="project.dev",
            config_revision=1,
            name="Developer Test",
            workspace_ref="workspace:task.dev",
            project_type="test",
            enabled_role_ids=(DEVELOPER_ROLE_ID,),
            enabled_agent_ids=(agent.agent_id,),
        ),
        roles=(developer_role(),),
        agents=(agent,),
        profiles=(profile,),
    )
    scope = RunScope(project_id="project.dev", task_id="task.dev", run_id="run.dev")
    request = ProviderExecutionRequest(
        request_id="request.dev",
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        step_id="step.dev",
        attempt_id="attempt.dev",
        agent_id=agent.agent_id,
        profile_id=profile.profile_id,
        provider=ProviderIdentity(
            provider_id=provider_id,
            adapter_id="adapter.codex",
            adapter_version="1",
        ),
        instructions="Explicit instructions",
        workspace_ref=snapshot.project.workspace_ref,
        timeout_seconds=30,
    )
    policy = DeveloperToolPolicy(
        project_id=snapshot.project.project_id,
        snapshot_id=snapshot.snapshot_id,
        files=file_policy or WorkspaceFilePolicy(read_prefixes=(".",), write_prefixes=(".",)),
        commands=commands,
    )
    snapshot = snapshot.model_copy(update={"developer_tool_policy_sha256": policy.sha256})
    catalog = ReadOnlyDeveloperCatalog(snapshot)
    selected_catalog = cast(
        ProductCatalog, RevokingCatalog(catalog) if revoke_after_decision else catalog
    )
    grant_reader = grant_reader or MemoryPolicyGrantReader()
    grant_reader.set_policy(policy)
    action_journal = journal or MemoryJournal()
    broker = DeveloperTools(
        request=request,
        snapshot=snapshot,
        workspace=workspace,
        policy=policy,
        bindings=DeveloperToolBindings(
            bindings_root,
            expected_identity=expected_binding_root_identity,
        ),
        catalog=selected_catalog,
        grant_reader=grant_reader,
        action_journal=action_journal,
        clock=lambda: NOW,
        stop_event=asyncio.Event(),
        command_runner=command_runner,
        read_only=read_only,
    )
    return broker, workspace, policy, action_journal, cast(ProductCatalog, catalog)


def test_developer_broker_requires_the_exact_snapshot_policy_pin() -> None:
    profile = AccountProfile(
        profile_id="profile.dev", revision=1, name="Developer", provider_id="provider.codex"
    )
    agent = AgentDefinition(
        agent_id="agent.dev",
        revision=1,
        name="Developer Agent",
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        provider_id="provider.codex",
        profile_id=profile.profile_id,
    )
    policy = DeveloperToolPolicy(
        project_id="project.dev", snapshot_id="snapshot.dev", files=WorkspaceFilePolicy()
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id=policy.snapshot_id,
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.dev", revision=1, text="Instructions"
        ),
        project=ProjectDefinition(
            project_id=policy.project_id,
            config_revision=1,
            name="Developer",
            workspace_ref="workspace:dev",
            project_type="test",
            enabled_role_ids=(DEVELOPER_ROLE_ID,),
            enabled_agent_ids=(agent.agent_id,),
        ),
        roles=(developer_role(),),
        agents=(agent,),
        profiles=(profile,),
        developer_tool_policy_sha256=policy.sha256,
    )
    scope = RunScope(project_id=policy.project_id, task_id="task.dev", run_id="run.dev")
    request = ProviderExecutionRequest(
        request_id="request.dev",
        snapshot_id=policy.snapshot_id,
        scope=scope,
        step_id="step.dev",
        attempt_id="attempt.dev",
        agent_id=agent.agent_id,
        profile_id=profile.profile_id,
        provider=ProviderIdentity(
            provider_id="provider.codex",
            adapter_id="adapter.codex-app-server",
            adapter_version="1",
        ),
        instructions="Instructions",
        workspace_ref=snapshot.project.workspace_ref,
        timeout_seconds=30,
    )
    for pin in (None, "0" * 64):
        unpinned_snapshot = snapshot.model_copy(update={"developer_tool_policy_sha256": pin})
        with pytest.raises(DeveloperToolError, match="exact Developer tool policy"):
            DeveloperTools._validate_lineage(request, unpinned_snapshot, policy)
    DeveloperTools._validate_lineage(request, snapshot, policy)


@pytest.mark.asyncio
async def test_file_tools_are_journaled_before_effect_and_cache_exact_duplicates(
    tmp_path: Path,
) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path)
    listed = await broker.perform("call.list", "harness_list_files", {})
    assert listed.success and '"src"' in listed.text and ".env" not in listed.text
    read = await broker.perform("call.read", "harness_read_file", {"path": "src/main.py"})
    assert read.success and read.text.endswith("\nprint('ok')")
    assert read.text.splitlines()[0].startswith("src/main.py: lines 1-1 of 1 total")
    original_authorize = broker._bindings.authorize
    original_write = broker._files.write_bytes
    claimed_action: list[str] = []

    def authorize_before_write(
        scope: RunScope,
        snapshot_id: str,
        action_id: str,
        intent_fingerprint: str,
        policy_sha256: str,
        allowed: bool,
        reason: str,
        authorized_at: datetime,
    ) -> tuple[DeveloperToolAuthorization, bool]:
        receipt, created = original_authorize(
            scope,
            snapshot_id,
            action_id,
            intent_fingerprint,
            policy_sha256,
            allowed,
            reason,
            authorized_at,
        )
        assert created
        claimed_action.append(receipt.action_id)
        return receipt, created

    def check_receipt_before_write(
        path: str, content: bytes, *, expected_sha256: str | None
    ) -> str:
        assert claimed_action
        receipt = broker._bindings.get_authorization(broker._request.scope, claimed_action[0])
        assert receipt is not None and receipt.allowed
        return original_write(path, content, expected_sha256=expected_sha256)

    setattr(broker._bindings, "authorize", authorize_before_write)
    setattr(broker._files, "write_bytes", check_receipt_before_write)
    write_args = {"path": "src/result.txt", "content": "approved"}
    written = await broker.perform("call.write", "harness_write_file", write_args)
    assert written.success and (workspace / "src" / "result.txt").read_text() == "approved"
    assert written.action is not None
    encoded_intent = written.action.intent.arguments_json
    assert "approved" not in encoded_intent
    assert hashlib.sha256(b"approved").hexdigest() in encoded_intent
    assert '"content_bytes":8' in encoded_intent
    assert written.action.intent.operation == "harness.tool.v1.harness_write_file"
    assert [entry.kind for entry in journal.entries] == ["INTENT", "INTENT", "INTENT"]
    assert journal.decision_calls == 0
    receipt = broker._bindings.get_authorization(
        broker._request.scope, written.action.intent.action_id
    )
    assert (
        receipt is not None
        and receipt.allowed
        and receipt.intent_fingerprint == written.action.intent.fingerprint
    )
    repeated = await broker.perform("call.write", "harness_write_file", write_args)
    assert repeated == written
    assert len(journal.entries) == 3
    changed = await broker.perform(
        "call.write", "harness_write_file", {"path": "src/result.txt", "content": "changed"}
    )
    assert not changed.success and (workspace / "src" / "result.txt").read_text() == "approved"
    mkdir = await broker.perform("call.mkdir", "harness_mkdir", {"path": "src/new-dir"})
    assert mkdir.success and (workspace / "src" / "new-dir").is_dir()
    await broker.close()


@pytest.mark.asyncio
async def test_read_only_broker_refuses_workspace_mutations_before_intent(tmp_path: Path) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path, read_only=True)
    calls = (
        ("harness_write_file", {"path": "src/new.py", "content": "new"}),
        (
            "harness_replace_in_file",
            {"path": "src/main.py", "old_text": "ok", "new_text": "changed"},
        ),
        ("harness_mkdir", {"path": "src/new-dir"}),
    )
    try:
        for tool_name, arguments in calls:
            result = await broker.perform(tool_name, tool_name, arguments)
            assert not result.success and result.action is None
            assert result.text == "workspace mutations are disabled in read-only sessions"
        assert journal.entries == []
        assert not (workspace / "src" / "new.py").exists()
        assert not (workspace / "src" / "new-dir").exists()
        assert (workspace / "src" / "main.py").read_text() == "print('ok')"
    finally:
        await broker.close()


@pytest.mark.asyncio
async def test_range_read_reaches_past_the_tool_result_cap(tmp_path: Path) -> None:
    broker, workspace, _, _, _ = fixture(tmp_path)
    lines = [f"line {number:05d} " + "x" * 40 for number in range(1, 5001)]
    (workspace / "src" / "big.txt").write_text("\n".join(lines) + "\n")
    first = await broker.perform("call.big.1", "harness_read_file", {"path": "src/big.txt"})
    assert first.success and len(first.text.encode()) < 65536
    assert first.text.splitlines()[0].startswith("src/big.txt: lines 1-")
    assert "of 5000 total (more lines follow" in first.text.splitlines()[0]
    tail = await broker.perform(
        "call.big.2",
        "harness_read_file",
        {"path": "src/big.txt", "start_line": 4990, "max_lines": 20},
    )
    assert tail.success
    assert tail.text.splitlines()[0] == "src/big.txt: lines 4990-5000 of 5000 total (end of file)"
    assert tail.text.splitlines()[-1] == lines[-1]
    bad = await broker.perform(
        "call.big.3", "harness_read_file", {"path": "src/big.txt", "max_lines": 1001}
    )
    assert not bad.success
    await broker.close()


@pytest.mark.asyncio
async def test_replace_in_file_applies_only_to_one_exact_occurrence(tmp_path: Path) -> None:
    broker, workspace, _, _, _ = fixture(tmp_path)
    target = workspace / "src" / "doc.txt"
    target.write_text("alpha\nbeta\nalpha again\n")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    ambiguous = await broker.perform(
        "call.rep.2",
        "harness_replace_in_file",
        {"path": "src/doc.txt", "old_text": "alpha", "new_text": "x"},
    )
    assert not ambiguous.success and "occurs 2 times" in ambiguous.text
    missing = await broker.perform(
        "call.rep.0",
        "harness_replace_in_file",
        {"path": "src/doc.txt", "old_text": "gamma", "new_text": "x"},
    )
    assert not missing.success and "not found" in missing.text
    stale = await broker.perform(
        "call.rep.stale",
        "harness_replace_in_file",
        {
            "path": "src/doc.txt",
            "old_text": "beta",
            "new_text": "x",
            "expected_sha256": "0" * 64,
        },
    )
    assert not stale.success and "expected_sha256" in stale.text
    assert target.read_text() == "alpha\nbeta\nalpha again\n"
    done = await broker.perform(
        "call.rep.1",
        "harness_replace_in_file",
        {
            "path": "src/doc.txt",
            "old_text": "beta",
            "new_text": "SECRET-NEW",
            "expected_sha256": digest,
        },
    )
    assert done.success and done.action is not None
    assert target.read_text() == "alpha\nSECRET-NEW\nalpha again\n"
    intent = done.action.intent
    assert intent.operation == "harness.tool.v1.harness_replace_in_file"
    assert "SECRET-NEW" not in intent.arguments_json and "beta" not in intent.arguments_json
    assert hashlib.sha256(b"SECRET-NEW").hexdigest() in intent.arguments_json
    assert '"old_text_bytes":4' in intent.arguments_json
    receipt = broker._bindings.get_authorization(broker._request.scope, intent.action_id)
    assert receipt is not None and receipt.allowed
    protected = workspace / "package.json"
    protected.write_text("{}")
    refused = await broker.perform(
        "call.rep.protected",
        "harness_replace_in_file",
        {"path": "package.json", "old_text": "{}", "new_text": "[]"},
    )
    assert not refused.success and protected.read_text() == "{}"
    denied = await broker.perform(
        "call.rep.env",
        "harness_replace_in_file",
        {"path": ".env", "old_text": "never", "new_text": "x"},
    )
    assert not denied.success and (workspace / ".env").read_text() == "never exposed"
    await broker.close()


@pytest.mark.asyncio
async def test_developer_protected_config_and_unknown_commands_are_denied(
    tmp_path: Path,
) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path)
    protected = await broker.perform(
        "call.package", "harness_write_file", {"path": "package.json", "content": "{}"}
    )
    assert not protected.success and protected.action is not None
    receipt = broker._bindings.get_authorization(
        broker._request.scope, protected.action.intent.action_id
    )
    assert receipt is not None and not receipt.allowed and journal.decision_calls == 0
    workflow = await broker.perform("call.workflow", "harness_mkdir", {"path": ".github/workflows"})
    assert not workflow.success and not (workspace / ".github").exists()
    assert not (workspace / "package.json").exists()
    for index, path in enumerate((".gitignore", ".gitattributes", "pyproject.toml")):
        denied = await broker.perform(
            f"call.protected.{index}",
            "harness_write_file",
            {"path": path, "content": "changed"},
        )
        assert not denied.success and denied.action is not None
    unknown = await broker.perform(
        "call.command", "harness_run_command", {"command_id": "test.unlisted"}
    )
    assert not unknown.success and unknown.action is not None
    assert unknown.action.outcome == "FAILED"
    await broker.close()


@pytest.mark.asyncio
async def test_path_denial_precedes_local_authorization_and_journal_failure_prevents_write(
    tmp_path: Path,
) -> None:
    denied_journal = MemoryJournal()
    broker, workspace, _, _, _ = fixture(
        tmp_path / "denied",
        file_policy=WorkspaceFilePolicy(read_prefixes=("src",), write_prefixes=("src",)),
        journal=denied_journal,
    )
    denied = await broker.perform(
        "call.denied", "harness_write_file", {"path": "outside.txt", "content": "no"}
    )
    assert not denied.success and denied.action is not None
    receipt = broker._bindings.get_authorization(
        broker._request.scope, denied.action.intent.action_id
    )
    assert receipt is not None and not receipt.allowed
    assert not (workspace / "outside.txt").exists()
    await broker.close()

    failed_journal = MemoryJournal(fail_intent=True)
    broker, workspace, _, _, _ = fixture(tmp_path / "journal-failure", journal=failed_journal)
    failed = await broker.perform(
        "call.failed", "harness_write_file", {"path": "src/no.txt", "content": "no"}
    )
    assert not failed.success and failed.action is None
    assert not (workspace / "src" / "no.txt").exists()
    await broker.close()


@pytest.mark.asyncio
async def test_local_authorization_commit_failure_prevents_effect_and_marks_intent_ambiguous(
    tmp_path: Path,
) -> None:
    journal = MemoryJournal()
    broker, workspace, _, _, _ = fixture(tmp_path, journal=journal)

    def fail_authorize(
        scope: RunScope,
        snapshot_id: str,
        action_id: str,
        intent_fingerprint: str,
        policy_sha256: str,
        allowed: bool,
        reason: str,
        authorized_at: datetime,
    ) -> NoReturn:
        raise OSError("synthetic local receipt failure")

    setattr(broker._bindings, "authorize", fail_authorize)
    result = await broker.perform(
        "call.failed", "harness_write_file", {"path": "src/no.txt", "content": "no"}
    )
    assert not result.success and result.action is None and result.ambiguous
    assert len(journal.entries) == 1 and journal.entries[0].kind == "INTENT"
    assert journal.decision_calls == 0
    assert not (workspace / "src" / "no.txt").exists()
    await broker.close()


@pytest.mark.asyncio
async def test_visible_write_and_mkdir_fsync_failures_are_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker, workspace, _, _, _ = fixture(tmp_path)
    real_fsync = os.fsync
    original_write = broker._files.write_bytes
    write_calls = 0

    def fail_second_fsync(fd: int) -> None:
        nonlocal write_calls
        write_calls += 1
        if write_calls == 2:
            raise OSError(errno.EIO, "synthetic directory sync failure")
        real_fsync(fd)

    def write_with_directory_sync_failure(
        path: str, content: bytes, *, expected_sha256: str | None
    ) -> str:
        with monkeypatch.context() as patcher:
            patcher.setattr(os, "fsync", fail_second_fsync)
            return original_write(path, content, expected_sha256=expected_sha256)

    setattr(broker._files, "write_bytes", write_with_directory_sync_failure)
    written = await broker.perform(
        "call.uncertain.write",
        "harness_write_file",
        {"path": "src/uncertain.txt", "content": "visible"},
    )
    assert not written.success and written.ambiguous and written.action is not None
    assert written.action.outcome == "UNKNOWN"
    assert (workspace / "src" / "uncertain.txt").read_text() == "visible"

    def fail_directory_fsync(fd: int) -> None:
        raise OSError(errno.EIO, "synthetic directory sync failure")

    original_mkdir = broker._files.mkdir

    def mkdir_with_directory_sync_failure(path: str) -> None:
        with monkeypatch.context() as patcher:
            patcher.setattr(os, "fsync", fail_directory_fsync)
            original_mkdir(path)

    setattr(broker._files, "mkdir", mkdir_with_directory_sync_failure)
    made = await broker.perform(
        "call.uncertain.mkdir", "harness_mkdir", {"path": "src/uncertain-dir"}
    )
    assert not made.success and made.ambiguous and made.action is not None
    assert made.action.outcome == "UNKNOWN"
    assert (workspace / "src" / "uncertain-dir").is_dir()
    await broker.close()


@pytest.mark.asyncio
async def test_live_revocation_after_local_authorization_prevents_workspace_write(
    tmp_path: Path,
) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path, revoke_after_decision=True)
    result = await broker.perform(
        "call.revoked", "harness_write_file", {"path": "src/revoked.txt", "content": "no"}
    )
    assert not result.success and result.action is not None
    assert result.action.outcome == "FAILED"
    receipt = broker._bindings.get_authorization(
        broker._request.scope, result.action.intent.action_id
    )
    assert receipt is not None and receipt.allowed
    assert journal.decision_calls == 0
    assert not (workspace / "src" / "revoked.txt").exists()
    await broker.close()


@pytest.mark.asyncio
async def test_persisted_action_is_not_replayed_by_a_new_broker(tmp_path: Path) -> None:
    broker, workspace, policy, journal, _ = fixture(tmp_path)
    first = await broker.perform(
        "call.once", "harness_write_file", {"path": "src/once.txt", "content": "once"}
    )
    assert first.success
    second = DeveloperTools(
        request=broker._request,
        snapshot=broker._snapshot,
        workspace=workspace,
        policy=policy,
        bindings=broker._bindings,
        catalog=broker._catalog,
        grant_reader=broker._grant_reader,
        action_journal=journal,
        clock=lambda: NOW,
        stop_event=asyncio.Event(),
    )
    await broker.close()
    result = await second.perform(
        "call.once", "harness_write_file", {"path": "src/once.txt", "content": "once"}
    )
    assert not result.success and result.action is None and result.ambiguous
    assert (workspace / "src" / "once.txt").read_text() == "once"
    await second.close()


@pytest.mark.asyncio
async def test_changed_policy_cannot_rebind_same_run(tmp_path: Path) -> None:
    broker, workspace, policy, _, _ = fixture(tmp_path)
    changed = DeveloperToolPolicy(
        project_id=policy.project_id,
        snapshot_id=policy.snapshot_id,
        files=WorkspaceFilePolicy(read_prefixes=("src",), write_prefixes=("src",)),
    )
    changed_snapshot = broker._snapshot.model_copy(
        update={"developer_tool_policy_sha256": changed.sha256}
    )
    cast(MemoryPolicyGrantReader, broker._grant_reader).set_policy(changed)
    with pytest.raises(DeveloperToolError, match="snapshot provenance"):
        DeveloperTools(
            request=broker._request,
            snapshot=changed_snapshot,
            workspace=workspace,
            policy=changed,
            bindings=broker._bindings,
            catalog=broker._catalog,
            grant_reader=broker._grant_reader,
            action_journal=broker._journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    with pytest.raises(DeveloperToolBindingConflict):
        broker._bindings.pin(
            broker._request.scope, broker._request.snapshot_id, changed.policy_json
        )
    await broker.close()


def test_policy_json_inverse_preserves_number_types_and_rejects_coercions() -> None:
    def make_policy(timeout_seconds: int | float) -> DeveloperToolPolicy:
        return DeveloperToolPolicy(
            project_id="project.codec",
            snapshot_id="snapshot.codec",
            files=WorkspaceFilePolicy(read_prefixes=("src",), write_prefixes=("src",)),
            commands=(
                CommandSpec(
                    command_id="test.run",
                    executable=Path("/usr/bin/gnutrue"),
                    arguments=(),
                    working_directory=Path("/workspace"),
                    timeout_seconds=timeout_seconds,
                ),
            ),
        )

    integer_policy = make_policy(5)
    float_policy = make_policy(5.0)
    integer_round_trip = DeveloperToolPolicy.from_policy_json(integer_policy.policy_json)
    float_round_trip = DeveloperToolPolicy.from_policy_json(float_policy.policy_json)
    assert integer_round_trip.policy_json == integer_policy.policy_json
    assert float_round_trip.policy_json == float_policy.policy_json
    assert integer_round_trip.sha256 == integer_policy.sha256
    assert float_round_trip.sha256 == float_policy.sha256
    assert integer_policy.sha256 != float_policy.sha256

    malformed = [integer_policy.policy_json[:-1] + ',"policy_version":1}']
    base_data = cast(dict[str, object], json.loads(integer_policy.policy_json))
    command_data = cast(list[dict[str, object]], base_data["commands"])
    malformed_objects: list[dict[str, object]] = [
        {**base_data, "policy_version": True},
        {
            **base_data,
            "commands": [{**command_data[0], "output_limit_bytes": 65536.0}],
        },
        {
            **base_data,
            "commands": [{**command_data[0], "timeout_seconds": True}],
        },
        {
            **base_data,
            "commands": [{**command_data[0], "runtime_roots": ["/tmp"]}],
        },
        {**base_data, "unknown": 0},
    ]
    for changed in malformed_objects:
        malformed.append(
            json.dumps(
                changed, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
            )
        )
    for policy_json in malformed:
        with pytest.raises(ValueError):
            DeveloperToolPolicy.from_policy_json(policy_json)


@pytest.mark.asyncio
async def test_broker_rejects_a_modified_developer_role_definition(tmp_path: Path) -> None:
    broker, workspace, policy, journal, _ = fixture(tmp_path)
    altered_role = developer_role().model_copy(update={"base_instructions": "Changed source"})
    altered_snapshot = broker._snapshot.model_copy(update={"roles": (altered_role,)})
    with pytest.raises(DeveloperToolError):
        DeveloperTools(
            request=broker._request,
            snapshot=altered_snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=broker._catalog,
            grant_reader=broker._grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    await broker.close()


@pytest.mark.asyncio
async def test_commands_get_only_a_fresh_readable_snapshot_under_binding_root(
    tmp_path: Path,
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner()
    broker, workspace, _, _, _ = fixture(
        tmp_path,
        file_policy=WorkspaceFilePolicy(read_prefixes=("src",), write_prefixes=("src",)),
        commands=(spec,),
        command_runner=runner,
    )
    result = await broker.perform("call.run", "harness_run_command", {"command_id": "test.run"})
    assert result.success and "stdout:\nok" in result.text
    snapshot = runner.roots[0]
    assert snapshot.parent == broker._bindings.root
    assert not snapshot.exists()
    assert (workspace / ".env").read_bytes() == b"never exposed"
    await broker.close()


@pytest.mark.asyncio
async def test_command_revocation_during_snapshot_copy_prevents_dispatch_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner()
    broker, _, _, _, catalog = fixture(
        tmp_path,
        commands=(spec,),
        command_runner=runner,
    )

    class RevocableCatalog:
        revoked = False

        def get_role(self, role_id: str, revision: int) -> StoredRole | None:
            return catalog.get_role(role_id, revision)

        def get_live_restrictions(
            self, role_id: str, revision: int, profile_id: str
        ) -> LiveRestrictions:
            restrictions = catalog.get_live_restrictions(role_id, revision, profile_id)
            if self.revoked:
                return restrictions.model_copy(
                    update={"permits_attempt": False, "profile_enabled": False}
                )
            return restrictions

    live_catalog = RevocableCatalog()
    setattr(broker, "_catalog", live_catalog)
    create_snapshot = broker._create_snapshot

    def create_then_revoke() -> Path:
        root = create_snapshot()
        live_catalog.revoked = True
        return root

    monkeypatch.setattr(broker, "_create_snapshot", create_then_revoke)
    result = await broker.perform(
        "call.run.revoked", "harness_run_command", {"command_id": "test.run"}
    )

    assert not result.success and result.action is not None
    assert result.action.outcome == "FAILED"
    assert result.action.dispatched_at is None
    assert runner.roots == []
    assert list(broker._bindings.root.glob("harness-command-input-*")) == []
    await broker.close()


@pytest.mark.asyncio
async def test_launch_pinned_binding_root_change_after_copy_prevents_command_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner()
    broker, _, _, _, _ = fixture(
        tmp_path,
        commands=(spec,),
        command_runner=runner,
        pin_binding_root=True,
    )
    bindings_root = broker._bindings.root
    copied = tmp_path / "prepared-command-input"
    copied.mkdir(mode=0o700)

    def replace_root_after_copy() -> Path:
        bindings_root.rename(tmp_path / "bindings.moved")
        bindings_root.mkdir(mode=0o700)
        return copied

    monkeypatch.setattr(broker, "_create_snapshot", replace_root_after_copy)
    result = await broker.perform(
        "call.pinned-root", "harness_run_command", {"command_id": "test.run"}
    )

    assert not result.success
    assert runner.roots == []
    assert not copied.exists()
    await broker.close()


@pytest.mark.asyncio
async def test_changed_policy_during_command_snapshot_prevents_dispatch_and_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner()
    grant_reader = MemoryPolicyGrantReader()
    broker, workspace, policy, journal, _ = fixture(
        tmp_path,
        commands=(spec,),
        command_runner=runner,
        grant_reader=grant_reader,
    )
    create_snapshot = broker._create_snapshot

    def create_then_change_grant() -> Path:
        root = create_snapshot()
        grant_reader.digests[(policy.project_id, policy.snapshot_id)] = "0" * 64
        return root

    monkeypatch.setattr(broker, "_create_snapshot", create_then_change_grant)
    result = await broker.perform(
        "call.run.changed-grant", "harness_run_command", {"command_id": "test.run"}
    )

    assert not result.success and result.action is not None
    assert result.action.outcome == "FAILED"
    assert result.action.dispatched_at is None
    assert runner.roots == []
    assert (workspace / "src" / "main.py").read_bytes() == b"print('ok')"
    assert len(journal.entries) == 1 and journal.entries[0].kind == "INTENT"
    assert list(broker._bindings.root.glob("harness-command-input-*")) == []
    await broker.close()


@pytest.mark.asyncio
async def test_cached_success_is_not_returned_after_current_policy_changes(
    tmp_path: Path,
) -> None:
    grant_reader = MemoryPolicyGrantReader()
    broker, _, policy, _, _ = fixture(tmp_path, grant_reader=grant_reader)
    first = await broker.perform("call.read.cached", "harness_read_file", {"path": "src/main.py"})
    assert first.success and "print('ok')" in first.text

    grant_reader.digests[(policy.project_id, policy.snapshot_id)] = "0" * 64
    repeated = await broker.perform(
        "call.read.cached", "harness_read_file", {"path": "src/main.py"}
    )

    assert not repeated.success
    assert "print('ok')" not in repeated.text
    assert repeated.action == first.action
    await broker.close()


@pytest.mark.asyncio
async def test_cached_output_is_withheld_when_binding_root_changes_during_grant_read(
    tmp_path: Path,
) -> None:
    grant_reader = MemoryPolicyGrantReader()
    broker, _, _, _, _ = fixture(tmp_path, grant_reader=grant_reader, pin_binding_root=True)
    first = await broker.perform("call.root.cached", "harness_read_file", {"path": "src/main.py"})
    assert first.success and "print('ok')" in first.text
    root = broker._bindings.root

    def replace_root_during_grant_read() -> None:
        root.rename(tmp_path / "bindings.moved")
        root.mkdir(mode=0o700)

    grant_reader.on_read = replace_root_during_grant_read
    replay = await broker.perform("call.root.cached", "harness_read_file", {"path": "src/main.py"})

    assert not replay.success
    assert "print('ok')" not in replay.text
    assert replay.text == "current authorization no longer permits the cached result"
    await broker.close()


@pytest.mark.asyncio
async def test_cached_output_and_new_effect_refuse_later_role_reapproval(
    tmp_path: Path,
) -> None:
    broker, workspace, _, _, catalog = fixture(tmp_path)
    catalog_facts = cast(ReadOnlyDeveloperCatalog, catalog)
    first = await broker.perform("call.read.approval", "harness_read_file", {"path": "src/main.py"})
    assert first.success and "print('ok')" in first.text

    later_approval = RoleApproval(
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        sequence=3,
        actor="offline.reapproved",
        approved_at=datetime(2026, 11, 26, tzinfo=UTC),
    )
    catalog_facts.current_restriction_approval = later_approval
    repeated = await broker.perform(
        "call.read.approval", "harness_read_file", {"path": "src/main.py"}
    )
    catalog_facts.current_approval = later_approval
    denied_write = await broker.perform(
        "call.write.approval", "harness_write_file", {"path": "src/new.txt", "content": "no"}
    )

    assert not repeated.success and "print('ok')" not in repeated.text
    assert repeated.action == first.action
    assert not denied_write.success and denied_write.action is not None
    assert denied_write.action.outcome == "FAILED"
    assert not (workspace / "src" / "new.txt").exists()
    await broker.close()


@pytest.mark.asyncio
async def test_broker_admission_refuses_later_approval_for_old_snapshot(
    tmp_path: Path,
) -> None:
    broker, workspace, policy, journal, catalog = fixture(tmp_path)
    catalog_facts = cast(ReadOnlyDeveloperCatalog, catalog)
    changed_snapshot = broker._snapshot.model_copy(
        update={"created_at": datetime(2026, 11, 26, tzinfo=UTC)}
    )
    with pytest.raises(DeveloperToolError, match="snapshot provenance"):
        DeveloperTools(
            request=broker._request,
            snapshot=changed_snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=catalog,
            grant_reader=broker._grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    later_approval = RoleApproval(
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        sequence=3,
        actor="offline.reapproved",
        approved_at=datetime(2026, 11, 26, tzinfo=UTC),
    )

    catalog_facts.current_restriction_approval = later_approval
    with pytest.raises(DeveloperToolError, match="current Developer approval differs"):
        DeveloperTools(
            request=broker._request,
            snapshot=broker._snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=catalog,
            grant_reader=broker._grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    catalog_facts.current_restriction_approval = catalog_facts.snapshot_approval
    catalog_facts.current_approval = later_approval
    with pytest.raises(DeveloperToolError, match="current Developer approval differs"):
        DeveloperTools(
            request=broker._request,
            snapshot=broker._snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=catalog,
            grant_reader=broker._grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    await broker.close()


@pytest.mark.asyncio
async def test_broker_admission_refuses_test_only_agent_provenance(tmp_path: Path) -> None:
    broker, workspace, policy, journal, catalog = fixture(tmp_path)
    catalog_facts = cast(ReadOnlyDeveloperCatalog, catalog)
    catalog_facts.set_agent_status("TEST_ONLY")

    with pytest.raises(DeveloperToolError, match="snapshot provenance"):
        DeveloperTools(
            request=broker._request,
            snapshot=broker._snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=catalog,
            grant_reader=broker._grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    await broker.close()


@pytest.mark.asyncio
async def test_cached_failed_command_output_is_not_returned_after_policy_changes(
    tmp_path: Path,
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner(
        exit_code=1,
        stdout=b"partial stdout",
        stderr=b"failure details",
        timed_out=True,
    )
    grant_reader = MemoryPolicyGrantReader()
    broker, _, policy, _, _ = fixture(
        tmp_path,
        commands=(spec,),
        command_runner=runner,
        grant_reader=grant_reader,
    )
    args = {"command_id": "test.run"}
    first = await broker.perform("call.command.failed", "harness_run_command", args)
    assert not first.success and not first.ambiguous
    assert "partial stdout" in first.text and "failure details" in first.text
    assert first.action is not None and first.action.outcome == "FAILED"

    grant_reader.digests[(policy.project_id, policy.snapshot_id)] = "0" * 64
    repeated = await broker.perform("call.command.failed", "harness_run_command", args)

    assert not repeated.success and not repeated.ambiguous
    assert "partial stdout" not in repeated.text and "failure details" not in repeated.text
    assert repeated.action == first.action
    assert len(runner.roots) == 1
    await broker.close()


@pytest.mark.asyncio
async def test_cancellation_during_cached_grant_recheck_is_propagated(
    tmp_path: Path,
) -> None:
    grant_reader = BlockingMemoryPolicyGrantReader()
    broker, _, _, _, _ = fixture(tmp_path, grant_reader=grant_reader)
    first = await broker.perform("call.read.cancel", "harness_read_file", {"path": "src/main.py"})
    assert first.success

    grant_reader.blocked = True
    retry = asyncio.create_task(
        broker.perform("call.read.cancel", "harness_read_file", {"path": "src/main.py"})
    )
    assert await asyncio.to_thread(grant_reader.read_started.wait, 2)
    retry.cancel()
    await asyncio.sleep(0)
    assert not retry.done()
    grant_reader.release_read.set()
    with pytest.raises(asyncio.CancelledError):
        await retry
    await broker.close()


@pytest.mark.asyncio
async def test_broker_admission_requires_current_exact_policy_grant(tmp_path: Path) -> None:
    grant_reader = MemoryPolicyGrantReader()
    broker, workspace, policy, journal, _ = fixture(tmp_path, grant_reader=grant_reader)
    grant_reader.digests[(policy.project_id, policy.snapshot_id)] = "0" * 64

    with pytest.raises(DeveloperToolError, match="current Developer policy grant"):
        DeveloperTools(
            request=broker._request,
            snapshot=broker._snapshot,
            workspace=workspace,
            policy=policy,
            bindings=broker._bindings,
            catalog=broker._catalog,
            grant_reader=grant_reader,
            action_journal=journal,
            clock=lambda: NOW,
            stop_event=asyncio.Event(),
        )
    await broker.close()


@pytest.mark.asyncio
async def test_stop_during_command_snapshot_prevents_dispatch_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = CommandSpec(
        command_id="test.run",
        executable=Path(os.path.realpath("/usr/bin/true")),
        arguments=(),
        working_directory=Path("/workspace"),
    )
    runner = FakeCommandRunner()
    broker, _, _, _, _ = fixture(
        tmp_path,
        commands=(spec,),
        command_runner=runner,
    )
    create_snapshot = broker._create_snapshot
    event_loop = asyncio.get_running_loop()

    def create_then_stop() -> Path:
        root = create_snapshot()
        event_loop.call_soon_threadsafe(broker._stop_event.set)
        return root

    monkeypatch.setattr(broker, "_create_snapshot", create_then_stop)
    result = await broker.perform(
        "call.run.stopped", "harness_run_command", {"command_id": "test.run"}
    )

    assert not result.success and result.action is not None
    assert result.action.outcome == "FAILED"
    assert result.action.dispatched_at is None
    assert runner.roots == []
    assert list(broker._bindings.root.glob("harness-command-input-*")) == []
    await broker.close()


@pytest.mark.asyncio
async def test_mediated_intent_is_unknown_until_action_record_settles_it(
    tmp_path: Path,
) -> None:
    broker, _, _, journal, _ = fixture(tmp_path)
    result = await broker.perform("call.recovery", "harness_read_file", {"path": "src/main.py"})
    assert result.success and result.action is not None
    invocation = ProviderInvocationRecord(
        plan=ProviderInvocationPlan(request=broker._request, live_actions="PROVIDER_REQUESTED"),
        registered_at=NOW,
    )
    unrelated = result.action.intent.model_copy(
        update={"action_id": "action.unrelated", "operation": "other.read"}
    )
    entries = (
        *journal.entries,
        LiveActionEntry(
            sequence=len(journal.entries) + 1,
            kind="INTENT",
            intent=unrelated,
            recorded_at=NOW,
        ),
    )
    unknown = unknown_outcome_action_ids(invocation, entries)
    assert result.action.intent.action_id in unknown
    assert unrelated.action_id not in unknown
    await broker.close()


@pytest.mark.asyncio
async def test_concurrent_brokers_only_dispatch_the_creator_of_local_claim(
    tmp_path: Path,
) -> None:
    journal = ConcurrentJournal()
    first, workspace, policy, _, _ = fixture(tmp_path, journal=journal)
    second = DeveloperTools(
        request=first._request,
        snapshot=first._snapshot,
        workspace=workspace,
        policy=policy,
        bindings=DeveloperToolBindings(first._bindings.root),
        catalog=first._catalog,
        grant_reader=first._grant_reader,
        action_journal=journal,
        clock=lambda: NOW,
        stop_event=asyncio.Event(),
    )
    count = 0
    count_lock = threading.Lock()
    for broker in (first, second):
        original = broker._files.write_bytes

        def count_write(
            path: str,
            content: bytes,
            *,
            expected_sha256: str | None,
            inner: Callable[..., str] = original,
        ) -> str:
            nonlocal count
            with count_lock:
                count += 1
            return inner(path, content, expected_sha256=expected_sha256)

        setattr(broker._files, "write_bytes", count_write)
    results = await asyncio.gather(
        first.perform(
            "call.race", "harness_write_file", {"path": "src/race.txt", "content": "one"}
        ),
        second.perform(
            "call.race", "harness_write_file", {"path": "src/race.txt", "content": "one"}
        ),
    )
    assert count == 1
    assert sum(result.success for result in results) == 1
    assert sum(result.ambiguous for result in results) == 1
    assert (workspace / "src" / "race.txt").read_text() == "one"
    assert len(journal.entries) == 1 and journal.decision_calls == 0
    await first.close()
    await second.close()


@pytest.mark.asyncio
async def test_stop_prevents_an_unstarted_operation(tmp_path: Path) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path)
    broker._stop_event.set()
    result = await broker.perform(
        "call.stop", "harness_write_file", {"path": "src/stop.txt", "content": "no"}
    )
    assert not result.success and result.action is None and not journal.entries
    assert not (workspace / "src" / "stop.txt").exists()
    await broker.close()


@pytest.mark.asyncio
async def test_cancelled_started_write_drains_before_broker_release(tmp_path: Path) -> None:
    broker, workspace, _, journal, _ = fixture(tmp_path)
    started = threading.Event()
    release = threading.Event()
    original_write = broker._files.write_bytes

    def gated_write(path: str, content: bytes, *, expected_sha256: str | None) -> str:
        started.set()
        if not release.wait(5):
            raise TimeoutError
        return original_write(path, content, expected_sha256=expected_sha256)

    setattr(broker._files, "write_bytes", gated_write)
    task = asyncio.create_task(
        broker.perform(
            "call.cancel", "harness_write_file", {"path": "src/cancel.txt", "content": "done"}
        )
    )
    assert await asyncio.to_thread(started.wait, 5)
    task.cancel()
    await asyncio.sleep(0.02)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (workspace / "src" / "cancel.txt").read_text() == "done"
    assert [entry.kind for entry in journal.entries] == ["INTENT"]
    await broker.close()
