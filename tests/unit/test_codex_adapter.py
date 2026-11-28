"""Behavior of the Codex app-server provider adapter against the scriptable fake server."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from codex_credential_support import GATE_CASES, GATE_REASONS, break_eligibility, seed_eligible
from pydantic import ValidationError
from receipt_digest_fixture import build_pinned_receipt
from scope_support import USER_MANAGER_AVAILABLE, stop_units, unit_loaded
from test_codex_app_server_client import _load_response_schema, schema_valid
from test_codex_recovery_capsule import _make_v2_capsule, _recapture_v2

import agent_harness.providers.codex.adapter as adapter_module
import agent_harness.providers.codex.launch as launch_module
from agent_harness.contracts.configuration import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    SecretReference,
)
from agent_harness.contracts.execution import (
    ActionIntent,
    AttemptRecord,
    ExecutionBundle,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.providers import (
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderProgressPayload,
    ProviderTerminalPayload,
)
from agent_harness.core.product_runner_rules import final_message
from agent_harness.providers import ActionPolicyDecision, ProviderAdapterResult
from agent_harness.providers.base import (
    DispatchAmbiguous,
    DispatchHandoffResult,
    JournalingProviderAdapter,
    LiveActionDecision,
)
from agent_harness.providers.codex import method_policy
from agent_harness.providers.codex.adapter import (
    CodexAdapterSettings,
    CodexAppServerAdapter,
    CodexCredentialNotEligibleError,
    CodexLaunchBoundaryError,
    CodexLeftoverUnitError,
    CodexNonProviderError,
    CodexProfileBusyError,
    CodexRoleEnforcementUnavailableError,
    CodexSubscriptionGuardError,
    _Outcome,
    _Session,
)
from agent_harness.providers.codex.client import (
    DECLINE_RESULTS,
    AppServerClient,
    AppServerStreams,
    ClientLimits,
    ExternalAppServerJoinReceipt,
    LaunchSpec,
    TerminationReport,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.credential_eligibility import require_eligible_credential
from agent_harness.providers.codex.identity import IDENTITY
from agent_harness.providers.codex.launch import (
    ProfileHolder,
    ProfileLock,
    ScopeSettings,
    list_profile_units,
    scope_cgroup_empty,
    stop_unit_and_prove_empty,
    try_lock_profile,
)
from agent_harness.providers.codex.profile_home import (
    CodexLaunchSpec,
    prepare_launch,
    prepare_profile_home,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, capsule_sha256
from agent_harness.runtime.product_process_use_pump import (
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestPump,
    ProductProcessUseRequestRejected,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    OwnerProcessUsePort,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state import (
    ExecutionWriteRequest,
    ProviderInvocationPlan,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
)
from agent_harness.state.invocations import (
    InvocationActionJournal,
    ProcessUseJournalStore,
    ProviderInvocationKey,
)

FAKE_SERVER = Path(__file__).resolve().parents[1] / "codex_fake_app_server.py"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
SCOPE = RunScope(project_id="project.fixture", task_id="task.fixture", run_id="run.fixture")
FAST = ClientLimits(
    default_call_timeout=5.0,
    handshake_timeout=5.0,
    server_request_timeout=5.0,
    close_grace=0.5,
    term_wait=0.5,
    kill_wait=3.0,
    exit_drain=0.1,
)
FAKE_SANDBOX = {
    "type": "workspaceWrite",
    "networkAccess": False,
    "excludeSlashTmp": True,
    "excludeTmpdirEnvVar": True,
}

FIXTURE_PROFILE = "profile.fixture"

COMMAND_APPROVAL = "item/commandExecution/requestApproval"
FILE_APPROVAL = "item/fileChange/requestApproval"
PERMISSIONS_APPROVAL = "item/permissions/requestApproval"


# ---- fixtures ------------------------------------------------------------------------------


def make_snapshot(
    *, role_id: str = "role.fixture", role_revision: int = 1, role_name: str = "Fixture role"
) -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=SCOPE.project_id,
        config_revision=1,
        name="Fixture project",
        workspace_ref="workspace:fixture",
        project_type="test",
        enabled_role_ids=(role_id,),
        enabled_agent_ids=("agent.fixture",),
    )
    role = RoleDefinition(role_id=role_id, revision=role_revision, name=role_name)
    agent = AgentDefinition(
        agent_id="agent.fixture",
        revision=1,
        name="Fixture agent",
        role_id=role.role_id,
        role_revision=role_revision,
        provider_id=IDENTITY.provider_id,
        profile_id="profile.fixture",
    )
    profile = AccountProfile(
        profile_id=agent.profile_id,
        revision=1,
        name="Fixture profile",
        provider_id=agent.provider_id,
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.fixture",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.fixture", revision=1, text="Opaque fixture instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_request(**changes: object) -> ProviderExecutionRequest:
    values: dict[str, object] = {
        "request_id": "request.fixture",
        "snapshot_id": "snapshot.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "attempt_id": "attempt.fixture",
        "agent_id": "agent.fixture",
        "profile_id": "profile.fixture",
        "provider": IDENTITY,
        "instructions": "Write the answer into answer.txt",
        "workspace_ref": "workspace:fixture",
        "model_selection": "opaque-model",
        "timeout_seconds": 20,
    }
    values.update(changes)
    return ProviderExecutionRequest.model_validate(values)


def make_attempt() -> AttemptRecord:
    return AttemptRecord(
        attempt_id="attempt.fixture",
        scope=SCOPE,
        step_id="step.fixture",
        agent_id="agent.fixture",
        provider_id=IDENTITY.provider_id,
        profile_id="profile.fixture",
        attempt_number=1,
        outcome="PENDING",
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pre_handler_cancel", "auth_added_after_preflight"),
    [(False, False), (True, False), (False, True)],
)
async def test_owner_mode_launches_only_through_typed_fake_owner_port(
    tmp_path: Path,
    pre_handler_cancel: bool,
    auth_added_after_preflight: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capsule = _make_v2_capsule(tmp_path).model_copy(
        update={"project_profiles": ((SCOPE.project_id, "alpha"),)}
    )
    codex_path = next(
        Path(item.identity.physical.path) for item in capsule.executables if item.name == "codex"
    )
    log = tmp_path / "fake-server.log"
    scenario_path = tmp_path / "fake-server.json"
    scenario_path.write_text(
        json.dumps({"effective": {"sandbox": dict(FAKE_SANDBOX)}, "turn": [{"op": "complete"}]}),
        encoding="ascii",
    )
    codex_path.write_text(
        "#!/bin/sh\n"
        f'exec "{sys.executable}" -I "{FAKE_SERVER}" --log "{log}" '
        f'--scenario "{scenario_path}" "$@"\n',
        encoding="ascii",
    )
    codex_path.chmod(codex_path.stat().st_mode | stat.S_IXUSR)
    capsule = _recapture_v2(capsule, provider_runtime_digest="a" * 64)
    seed_eligible(Path(capsule.profiles_root.path), "alpha")
    executable_paths = {
        item.name: Path(item.identity.physical.path) for item in capsule.executables
    }

    class FakeOwnerPort:
        request: TaskProcessUseLaunchRequest | None = None
        placement: ProcessUseLaunchPlacement | None = None
        process: asyncio.subprocess.Process | None = None
        lock_source: ProfileLock | None = None
        argv: tuple[str, ...] = ()
        resolved: bool = False

        async def launch_handler(
            self,
            request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
            lock_source: ProfileLock,
        ) -> ProcessUseLaunchPlacement:
            assert type(request) is TaskProcessUseLaunchRequest
            assert getattr(lock_source, "held", False)
            self.request = request
            self.lock_source = lock_source
            self.argv = tuple(request.argv)
            if pre_handler_cancel:
                raise ProductProcessUseRequestCancelled("owner canceled before launch handler")
            self.process = await asyncio.create_subprocess_exec(
                *request.argv,
                cwd=request.cwd,
                env=dict(cast(Any, request.environment)),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            assert (
                self.process.stdin is not None
                and self.process.stdout is not None
                and self.process.stderr is not None
            )
            streams = AppServerStreams.from_asyncio_streams(
                self.process.stdin, self.process.stdout, self.process.stderr
            )
            self.placement = ProcessUseLaunchPlacement(
                request.request_id, "owner.result.fake", streams
            )
            return self.placement

        async def resolution_handler(
            self,
            request: ProcessUseResolutionRequest,
            session_join: ExternalAppServerJoinReceipt,
        ) -> ProcessUseTerminalReply:
            assert self.placement is not None and self.process is not None
            assert request.resolution == "FINISH"
            assert external_session_join_receipt_matches(self.placement.streams, session_join)
            self.process.terminate()
            await self.process.wait()
            self.resolved = True
            return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    owner_port = FakeOwnerPort()
    scope = ScopeSettings(
        systemd_run=Path(capsule.scope.systemd_run),
        systemctl=Path(capsule.scope.systemctl),
        env_binary=Path(capsule.scope.env_binary),
        launcher_path=capsule.scope.launcher_path,
        runtime_dir=Path(capsule.scope.runtime_dir),
        cgroup_root=Path(capsule.scope.cgroup_root),
        command_timeout=capsule.scope.command_timeout,
        stop_timeout=capsule.scope.stop_timeout,
        kill_wait=capsule.scope.kill_wait,
        join_timeout=capsule.scope.join_timeout,
        poll_interval=capsule.scope.poll_interval,
    )
    snapshot_values = make_snapshot().model_dump(mode="python")
    snapshot_values["agents"][0]["profile_id"] = "alpha"
    snapshot_values["profiles"][0]["profile_id"] = "alpha"
    snapshot = ConfigurationSnapshot.model_validate(snapshot_values)
    request = make_request(profile_id="alpha")
    attempt = make_attempt().model_copy(update={"profile_id": "alpha"})
    observed_launch_refusals: list[ProductProcessUseRequestCancelled] = []

    def make_adapter(owner_port: object) -> CodexAppServerAdapter:
        return CodexAppServerAdapter(
            CodexAdapterSettings(
                codex_binary=executable_paths["codex"],
                profiles_root=Path(capsule.profiles_root.path),
                path="/usr/bin:/bin",
                workspace_resolver=lambda _ref: tmp_path,
                scope=scope,
                client_limits=ClientLimits(**capsule.client.model_dump()),
                process_use_capsule=capsule,
                process_use_journal=cast(ProcessUseJournalStore, object()),
                owner_process_use_port=cast(OwnerProcessUsePort, owner_port),
            )
        )

    if auth_added_after_preflight:
        original_prepare = prepare_launch

        def prepare_then_add_auth_file(
            root: Path,
            profile_id: str,
            codex_binary: Path,
            **kwargs: Any,
        ) -> CodexLaunchSpec:
            launch_spec = original_prepare(root, profile_id, codex_binary, **kwargs)
            auth_file = launch_spec.layout.codex_home / "auth.json"
            auth_file.write_text("non-secret test marker (replaced)", encoding="ascii")
            auth_file.chmod(0o600)
            return launch_spec

        monkeypatch.setattr(adapter_module, "prepare_launch", prepare_then_add_auth_file)

    async def execute_child(owner_port: object) -> ProviderAdapterResult:
        try:
            return await make_adapter(owner_port).execute(request, snapshot, attempt)
        except ProductProcessUseRequestCancelled as error:
            observed_launch_refusals.append(error)
            raise

    pump = ProductProcessUseRequestPump(
        request_kind="TASK",
        launch_handler=owner_port.launch_handler,
        resolution_handler=owner_port.resolution_handler,
    )
    if auth_added_after_preflight:
        result = await pump.run_with_port(execute_child)
        assert result.exchange.result is not None
        assert result.exchange.result.outcome == "FAILED"
        assert result.exchange.result.effects == "NONE"
        assert owner_port.request is None
        assert owner_port.placement is None
        assert owner_port.process is None
        assert not pump.unresolved
        return

    if pre_handler_cancel:
        with pytest.raises(asyncio.CancelledError):
            await pump.run_with_port(execute_child)
        assert len(observed_launch_refusals) == 1
        assert type(observed_launch_refusals[0]) is ProductProcessUseRequestCancelled
        assert owner_port.request is not None
        assert owner_port.lock_source is not None and not owner_port.lock_source.held
        assert owner_port.placement is None
        assert owner_port.process is None
        assert not pump.unresolved
        return

    result = await pump.run_with_port(execute_child)

    assert owner_port.request is not None and owner_port.placement is not None
    launch_request = owner_port.request
    plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
    assert launch_request.runtime_id == capsule.runtime_id
    assert launch_request.generation_id == str(capsule.candidate_generation)
    assert launch_request.capsule_digest == capsule_sha256(capsule)
    assert launch_request.provider_id == IDENTITY.provider_id
    assert launch_request.profile_id == "alpha"
    assert launch_request.settings_digest == capsule.provider_runtime_digest
    assert launch_request.argv[0] == str(codex_path)
    assert launch_request.cwd.startswith("/")
    assert dict(cast(Any, launch_request.environment))["PATH"] == "/usr/bin:/bin"
    lock_identity = capsule.profiles[0].lock
    assert launch_request.profile_lock.device == lock_identity.device
    assert launch_request.profile_lock.inode == lock_identity.inode
    assert launch_request.profile_lock.uid == lock_identity.owner_uid
    assert launch_request.profile_lock.file_type == stat.S_IFREG
    assert launch_request.profile_lock.mode == lock_identity.mode
    assert launch_request.profile_lock.link_count == 1
    assert launch_request.invocation_key == ProviderInvocationKey(
        scope=request.scope, attempt_id=attempt.attempt_id, request_id=request.request_id
    )
    assert launch_request.attempt_id == attempt.attempt_id
    assert (
        launch_request.plan_digest
        == hashlib.sha256(plan.model_dump_json().encode("ascii")).hexdigest()
    )
    assert owner_port.resolved
    assert owner_port.argv == tuple(launch_request.argv)
    assert result.exchange.result is not None
    assert result.exchange.result.outcome == "SUCCEEDED", result.exchange.result.error
    assert result.exchange.result.process_terminated is True
    assert owner_port.argv[0] == str(codex_path)


@pytest.mark.asyncio
async def test_owner_cleanup_joins_session_resolves_owner_then_releases_lock() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    streams = AppServerStreams.from_asyncio_streams(process.stdin, process.stdout, process.stderr)
    placement = ProcessUseLaunchPlacement("owner.request.one", "owner.result.one", streams)
    order: list[str] = []

    class OwnerPort:
        async def request_resolution(
            self,
            request: ProcessUseResolutionRequest,
            *,
            session_join: object,
        ) -> ProcessUseTerminalReply:
            assert request == ProcessUseResolutionRequest(
                "owner.request.one", "owner.result.one", "FINISH"
            )
            assert session_join is not None
            order.append("resolve")
            process.terminate()
            await process.wait()
            return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    class Lock:
        released = False

        def release(self) -> None:
            assert order == ["resolve"]
            self.released = True
            order.append("release")

    session = _Session(make_request())
    session.owner_port = OwnerPort()  # type: ignore[assignment]
    session.owner_placement = placement
    session.client = AppServerClient.from_streams(
        streams,
        check_outgoing=method_policy.check_outgoing,
        limits=FAST,
    )
    lock = Lock()
    session.lock = lock  # type: ignore[assignment]
    watcher = asyncio.get_running_loop().create_future()
    await CodexAppServerAdapter._cleanup(session, watcher, "FINISH")
    assert session.owner_resolved
    assert lock.released
    assert order == ["resolve", "release"]
    process.stdin.close()


@pytest.mark.asyncio
async def test_owner_cleanup_rejects_unmatched_terminal_reply() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    streams = AppServerStreams.from_asyncio_streams(process.stdin, process.stdout, process.stderr)
    placement = ProcessUseLaunchPlacement("owner.request.one", "owner.result.one", streams)

    class OwnerPort:
        async def request_resolution(
            self,
            request: ProcessUseResolutionRequest,
            *,
            session_join: object,
        ) -> ProcessUseTerminalReply:
            assert session_join is not None
            process.terminate()
            await process.wait()
            return ProcessUseTerminalReply("owner.request.other", request.result_id, "RESOLVED")

    session = _Session(make_request())
    session.owner_port = OwnerPort()  # type: ignore[assignment]
    session.owner_launch_entered = True
    session.owner_placement = placement
    session.client = AppServerClient.from_streams(
        streams,
        check_outgoing=method_policy.check_outgoing,
        limits=FAST,
    )

    class Lock:
        held = True

        def release(self) -> None:
            self.held = False

    lock = Lock()
    session.lock = lock  # type: ignore[assignment]
    with pytest.raises(CodexLaunchBoundaryError) as caught:
        await CodexAppServerAdapter._cleanup(
            session, asyncio.get_running_loop().create_future(), "ABORT"
        )
    assert caught.value.contained is False
    assert not session.owner_resolved
    assert lock.held
    process.stdin.close()


@pytest.mark.asyncio
async def test_entered_owner_launch_cancel_retains_lock_and_is_not_contained() -> None:
    session = _Session(make_request())
    session.owner_launch_entered = True
    entered = asyncio.Event()
    never_reply = asyncio.Event()

    class Port:
        async def request_launch(self) -> None:
            assert asyncio.current_task() is session.owner_task
            entered.set()
            await never_reply.wait()

    port = Port()
    session.owner_port = cast(OwnerProcessUsePort, port)

    class Lock:
        held = True

        def release(self) -> None:
            self.held = False

    lock = Lock()
    session.lock = lock  # type: ignore[assignment]
    cancellation = asyncio.Event()

    async def tracked_child() -> None:
        session.owner_task = asyncio.current_task()
        session.owner_launch_call_active = True
        try:
            await port.request_launch()
        finally:
            session.owner_launch_call_active = False

    child = asyncio.create_task(tracked_child())
    watcher = asyncio.create_task(
        CodexAppServerAdapter._watch(session, cancellation, asyncio.get_running_loop().time() + 10)
    )
    await entered.wait()
    cancellation.set()
    with pytest.raises(asyncio.CancelledError):
        await child
    await watcher

    assert session.stop_reason == "CANCELLATION"
    assert not CodexAppServerAdapter._scope_empty(session, adapter_module._NOTHING_STARTED)
    await CodexAppServerAdapter._cleanup(
        session, asyncio.get_running_loop().create_future(), "ABORT"
    )
    assert lock.held


@pytest.mark.asyncio
async def test_cancelled_inline_owner_resolution_retains_lock_and_containment_unknown() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    streams = AppServerStreams.from_asyncio_streams(process.stdin, process.stdout, process.stderr)
    placement = ProcessUseLaunchPlacement("owner.request.one", "owner.result.one", streams)
    resolution_entered = asyncio.Event()
    blocked_reply = asyncio.Event()

    class OwnerPort:
        async def request_resolution(
            self,
            _request: ProcessUseResolutionRequest,
            *,
            session_join: object,
        ) -> ProcessUseTerminalReply:
            assert external_session_join_receipt_matches(
                streams,
                session_join,  # type: ignore[arg-type]
            )
            resolution_entered.set()
            await blocked_reply.wait()
            raise AssertionError("blocked resolution unexpectedly returned")

    class Lock:
        held = True

        def release(self) -> None:
            self.held = False

    session = _Session(make_request())
    session.owner_port = OwnerPort()  # type: ignore[assignment]
    session.owner_launch_entered = True
    session.owner_placement = placement
    session.client = AppServerClient.from_streams(
        streams,
        check_outgoing=method_policy.check_outgoing,
        limits=FAST,
    )
    lock = Lock()
    session.lock = lock  # type: ignore[assignment]
    cleanup_task = asyncio.create_task(
        CodexAppServerAdapter._cleanup(session, asyncio.get_running_loop().create_future(), "ABORT")
    )
    await resolution_entered.wait()
    cleanup_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cleanup_task

    assert lock.held
    assert not session.owner_resolved
    assert not CodexAppServerAdapter._scope_empty(session, adapter_module._NOTHING_STARTED)
    process.terminate()
    await process.wait()
    process.stdin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal_type", [ProductProcessUseRequestRejected, ProductProcessUseRequestCancelled]
)
async def test_typed_pre_handler_refusal_releases_lock_without_placement(
    refusal_type: type[BaseException],
) -> None:
    request = TaskProcessUseLaunchRequest(
        request_id="owner.request.one",
        runtime_id="runtime.one",
        generation_id="1",
        capsule_digest="a" * 64,
        provider_id=IDENTITY.provider_id,
        profile_id="profile.fixture",
        settings_digest="b" * 64,
        argv=("/fake/codex", "app-server"),
        environment={},
        cwd="/tmp",
        profile_lock=HeldProfileLockIdentity(
            profile_id="profile.fixture",
            device=1,
            inode=2,
            uid=3,
            file_type=stat.S_IFREG,
            mode=0o600,
            link_count=1,
        ),
        invocation_key=ProviderInvocationKey(
            scope=SCOPE, attempt_id="attempt.fixture", request_id="request.fixture"
        ),
        attempt_id="attempt.fixture",
        plan_digest="c" * 64,
    )

    class OwnerPort:
        async def request_launch(
            self, _request: TaskProcessUseLaunchRequest, *, lock_source: ProfileLock
        ) -> ProcessUseLaunchPlacement:
            raise refusal_type("owner pre-handler refusal")

    class Lock:
        held = True

        def release(self) -> None:
            self.held = False

    session = _Session(make_request())
    session.owner_port = OwnerPort()  # type: ignore[assignment]
    lock = Lock()
    session.lock = lock  # type: ignore[assignment]
    with pytest.raises(refusal_type):
        await CodexAppServerAdapter._request_owner_launch(
            session, request, cast(ProfileLock, object())
        )

    assert session.owner_launch_entered
    assert session.owner_launch_refused
    assert CodexAppServerAdapter._scope_empty(session, adapter_module._NOTHING_STARTED)
    await CodexAppServerAdapter._cleanup(
        session, asyncio.get_running_loop().create_future(), "ABORT"
    )
    assert not lock.held


@pytest.mark.parametrize(
    ("stop_reason", "outcome", "forced", "expected"),
    [
        (None, "SUCCEEDED", False, "FINISH"),
        ("CANCELLATION", "CANCELLED", False, "ABORT"),
        ("TIMEOUT", "FAILED", True, "ABORT"),
        (None, "UNKNOWN", False, "ABORT"),
    ],
)
def test_owner_resolution_requires_a_settled_exchange(
    stop_reason: str | None,
    outcome: str,
    forced: bool,
    expected: str,
) -> None:
    session = _Session(make_request())
    session.stop_reason = stop_reason  # type: ignore[assignment]
    draft = _Outcome(outcome, forced=forced)  # type: ignore[arg-type]
    assert CodexAppServerAdapter._owner_resolution(session, draft) == expected


def alive(pid: int) -> bool:
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat_text[stat_text.rfind(")") + 2] != "Z"


async def assert_gone(*pids: int) -> None:
    deadline = time.monotonic() + 3.0
    while any(alive(pid) for pid in pids) and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert not [pid for pid in pids if alive(pid)]


class Rig:
    """Fake codex binary, profile root, workspace and a runnable adapter."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.workspace = tmp_path / "workspace"
        self.workspace.mkdir()
        self.profiles = tmp_path / "profiles"
        self.profiles.mkdir()
        seed_eligible(self.profiles, "profile.fixture")
        self.log = tmp_path / "received.log"
        self.pidfile = tmp_path / "server.pid"
        self.scenario_path = tmp_path / "scenario.json"
        self.binary = tmp_path / "codex"
        self.write_binary()
        self.scenario()

    def write_binary(self) -> None:
        script = (
            "#!/bin/sh\n"
            f'echo $$ > "{self.pidfile}"\n'
            f'exec "{sys.executable}" -I "{FAKE_SERVER}" --log "{self.log}" '
            f'--scenario "{self.scenario_path}" "$@"\n'
        )
        self.binary.write_text(script)
        self.binary.chmod(self.binary.stat().st_mode | stat.S_IXUSR)

    def scenario(self, **values: Any) -> None:
        # The fake's own default sandbox lacks the two /tmp exclusions the adapter now
        # requires, so every scenario gets the real (hardened) shape unless it sets one.
        effective = dict(values.get("effective", {}))
        effective.setdefault("sandbox", dict(FAKE_SANDBOX))
        values["effective"] = effective
        self.scenario_path.write_text(json.dumps(values))

    def adapter(self, **changes: Any) -> CodexAppServerAdapter:
        values: dict[str, Any] = {
            "codex_binary": self.binary,
            "profiles_root": self.profiles,
            "path": "/usr/bin:/bin",
            "workspace_resolver": lambda ref: self.workspace,
            "scope": ScopeSettings(),
            "client_limits": FAST,
            "interrupt_grace_seconds": 1.0,
            "approval_timeout_seconds": 2.0,
        }
        values.update(changes)
        return CodexAppServerAdapter(CodexAdapterSettings(**values))

    async def run(
        self,
        *,
        adapter: CodexAppServerAdapter | None = None,
        request: ProviderExecutionRequest | None = None,
        **kwargs: Any,
    ) -> ProviderAdapterResult:
        chosen = adapter if adapter is not None else self.adapter()
        result = await chosen.execute(
            request if request is not None else make_request(),
            make_snapshot(),
            make_attempt(),
            **kwargs,
        )
        await self.assert_server_gone()
        return result

    async def assert_server_gone(self) -> None:
        if self.pidfile.exists():
            await assert_gone(int(self.pidfile.read_text()))

    def received(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(raw) for raw in self.log.read_text().splitlines()]

    def client_messages(self) -> list[dict[str, Any]]:
        """Client requests and notifications (not answers to server requests)."""
        return [message for message in self.received() if "method" in message]

    def methods(self) -> list[str]:
        return [message["method"] for message in self.client_messages()]

    def answers(self) -> dict[Any, Any]:
        """Wire results the client sent for server requests, by server request id."""
        return {
            message["id"]: message.get("result", message.get("error"))
            for message in self.received()
            if "method" not in message
        }

    def params_of(self, method: str) -> dict[str, Any]:
        found = [m for m in self.client_messages() if m["method"] == method]
        assert len(found) == 1, f"{method} sent {len(found)} times"
        params = found[0].get("params")
        assert isinstance(params, dict)
        return params

    async def wait_for_method(self, method: str, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while method not in self.methods():
            assert time.monotonic() < deadline, f"{method} never reached the server"
            await asyncio.sleep(0.02)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    # Every execution runs in a real transient scope named after the fixture profile; stop
    # whatever a failing test left behind so the next test starts clean.
    if not USER_MANAGER_AVAILABLE:
        pytest.skip("no reachable systemd user manager")
    try:
        yield Rig(tmp_path)
    finally:
        stop_units(FIXTURE_PROFILE)


def result_of(outcome: ProviderAdapterResult) -> ProviderExecutionResult:
    assert outcome.exchange.result is not None
    return outcome.exchange.result


def messages_of(outcome: ProviderAdapterResult) -> list[str]:
    return [
        event.payload.message
        for event in outcome.exchange.events
        if isinstance(event.payload, ProviderProgressPayload)
    ]


def agent_message(text: str, item_id: str = "msg-1") -> list[dict[str, Any]]:
    item = {"type": "agentMessage", "id": item_id, "text": text}
    return [{"op": "item", "phase": "completed", "item": item}]


def command_item(status: str, item_id: str = "cmd-1", **extra: Any) -> dict[str, Any]:
    item = {"type": "commandExecution", "id": item_id, "command": "ls", "status": status}
    item.update(extra)
    return item


def approval_turn(
    method: str, status: str, params: dict[str, Any] | None = None, item_type: str = "command"
) -> list[dict[str, Any]]:
    """A turn that asks for one approval, waits for the answer, then reports the item."""
    item_id = "cmd-1" if item_type == "command" else "fc-1"
    item = (
        command_item(status, exitCode=0)
        if item_type == "command"
        else {"type": "fileChange", "id": item_id, "changes": [], "status": status}
    )
    request_params = {"itemId": item_id}
    request_params.update(params or {})
    return [
        {"op": "server_request", "id": "srv-1", "method": method, "params": request_params},
        {"op": "await_reply", "id": "srv-1"},
        {"op": "item", "phase": "completed", "item": item},
        {"op": "complete", "status": "completed"},
    ]


async def allow(intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="test allow")


async def deny(intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=False, reason="test deny")


# ---- settings, identity and request validation ---------------------------------------------


def test_settings_validation(tmp_path: Path) -> None:
    def build(**changes: Any) -> CodexAdapterSettings:
        values: dict[str, Any] = {
            "codex_binary": tmp_path / "codex",
            "profiles_root": tmp_path,
            "path": "/bin",
            "workspace_resolver": lambda ref: tmp_path,
            "scope": ScopeSettings(),
        }
        values.update(changes)
        return CodexAdapterSettings(**values)

    build()
    with pytest.raises(ValueError, match="complete pinned settings"):
        build(owner_process_use_port=object())
    for bad in (
        {"codex_binary": "codex"},
        {"profiles_root": "root"},
        {"path": ""},
        {"workspace_resolver": None},
        {"scope": None},
        {"scope": "systemd"},
        {"interrupt_grace_seconds": 0},
        {"approval_timeout_seconds": -1},
        {"max_progress_events": 1},
        {"max_progress_text_bytes": 4},
        {"max_final_message_bytes": 4095},
        {"max_final_message_bytes": 1048577},
        {"max_action_argument_bytes": 8},
    ):
        with pytest.raises(ValueError):
            build(**bad)
    with pytest.raises(AttributeError):
        build().path = "/x"  # type: ignore[misc]


def test_scope_settings_are_required_and_the_adapter_never_runs_unscoped(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        CodexAdapterSettings(  # type: ignore[call-arg]
            codex_binary=tmp_path / "codex",
            profiles_root=tmp_path,
            path="/bin",
            workspace_resolver=lambda ref: tmp_path,
        )


def test_capabilities_declare_only_offline_documented_support(rig: Rig) -> None:
    capabilities = rig.adapter().capabilities
    assert capabilities.provider == IDENTITY
    by_id = {item.capability_id: item for item in capabilities.capabilities}
    supported = {key for key, item in by_id.items() if item.status == "SUPPORTED"}
    assert supported == {
        "execution.codex_app_server_turn",
        "actions.approval_routing",
        "execution.cancellation",
    }
    for key in supported:
        evidence = by_id[key].evidence
        assert evidence is not None
        assert evidence.source == "DOCUMENTATION"
        assert evidence.test_only is False
        assert "offline" in evidence.reference
    assert by_id["session.resume"].status == "UNSUPPORTED"
    for key in (
        "isolation.native_config",
        "execution.process_containment",
        "billing.metered_controls",
        "actions.external_write_control",
    ):
        assert by_id[key].status == "UNKNOWN"


async def test_journal_task_acquisition_skips_legacy_prefix_cleanup(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("journal-enabled acquisition must not use legacy unit cleanup")

    monkeypatch.setattr(adapter_module, "acquire_profile", forbidden)
    monkeypatch.setattr(launch_module, "list_profile_units", forbidden)
    monkeypatch.setattr(launch_module, "stop_unit_and_prove_empty", forbidden)
    adapter = rig.adapter(
        process_use_capsule=cast(RecoveryCapsuleV2, object()),
        process_use_journal=cast(ProcessUseJournalStore, object()),
    )
    session = adapter_module._Session(make_request())

    lock = await adapter._acquire_profile(session)
    try:
        assert session.lock is lock
        assert lock.held
    finally:
        lock.release()


async def test_request_validation_refuses_before_any_process(rig: Rig) -> None:
    rig.scenario()
    wrong_provider = make_request().model_copy(
        update={"provider": IDENTITY.model_copy(update={"adapter_id": "adapter.other"})}
    )
    cases: list[tuple[ProviderExecutionRequest, str]] = [
        (wrong_provider, "INVALID_REQUEST"),
        (make_request(instructions="   "), "INVALID_REQUEST"),
        (make_request(required_capability_ids=("session.resume",)), "UNSUPPORTED_CAPABILITY"),
        (make_request(required_capability_ids=("no.such.capability",)), "UNSUPPORTED_CAPABILITY"),
        (make_request(workspace_ref="workspace:other"), "INVALID_REQUEST"),
        (make_request(profile_id="profile.other"), "INVALID_REQUEST"),
    ]
    for request, kind in cases:
        outcome = await rig.run(request=request)
        result = result_of(outcome)
        assert result.outcome == "FAILED"
        assert result.error is not None and result.error.kind == kind
        assert result.effects == "NONE" and result.provider_session_ref is None
    assert not rig.log.exists()  # no process was ever started


async def test_unsupported_credential_reference_refuses_before_any_process(rig: Rig) -> None:
    profile = (
        make_snapshot()
        .profiles[0]
        .model_copy(
            update={"credential_ref": SecretReference(namespace="secrets", key="codex-profile")}
        )
    )
    snapshot = make_snapshot().model_copy(update={"profiles": (profile,)})

    result = result_of(await rig.adapter().execute(make_request(), snapshot, make_attempt()))

    assert result.outcome == "FAILED"
    assert result.error is not None
    assert result.error.kind == "UNSUPPORTED_CAPABILITY"
    assert result.effects == "NONE"
    assert result.provider_session_ref is None
    assert not rig.log.exists()


@pytest.mark.parametrize(
    ("revision", "name"),
    [(1, "Developer"), (9, "Renamed role"), (42, "Unrelated display name")],
)
async def test_reserved_developer_role_refuses_before_any_adapter_boundary(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, revision: int, name: str
) -> None:
    resolver_calls: list[str] = []
    lock_calls: list[bool] = []
    run_calls: list[bool] = []
    authorizer_calls: list[bool] = []

    def resolver(ref: str) -> Path:
        resolver_calls.append(ref)
        return rig.workspace

    adapter = rig.adapter(workspace_resolver=resolver)
    monkeypatch.setattr(adapter, "_acquire_profile", lambda session: lock_calls.append(True))
    monkeypatch.setattr(adapter, "_run", lambda *args: run_calls.append(True))

    async def allow(intent: ActionIntent) -> ActionPolicyDecision:
        authorizer_calls.append(True)
        return ActionPolicyDecision(allowed=True, reason="test")

    with pytest.raises(CodexRoleEnforcementUnavailableError) as refused:
        await adapter.execute(
            make_request(),
            make_snapshot(role_id="role.developer", role_revision=revision, role_name=name),
            make_attempt(),
            authorizer=allow,
        )

    error = refused.value
    assert error.code == "ROLE_ENFORCEMENT_UNAVAILABLE"
    assert error.role_id == "role.developer"
    assert error.role_revision == revision
    assert error.profile_id == "profile.fixture"
    assert error.contained is True and error.process_started is False
    assert str(error) == "role execution is unavailable"
    assert not resolver_calls
    assert not lock_calls
    assert not run_calls
    assert not authorizer_calls
    assert rig.methods() == []


async def test_unselected_developer_definition_does_not_block_fixture_role(rig: Rig) -> None:
    fixture = make_snapshot()
    developer = RoleDefinition(role_id="role.developer", revision=7, name="Passive definition")
    developer_agent = AgentDefinition(
        agent_id="agent.developer",
        revision=1,
        name="Developer Agent",
        role_id=developer.role_id,
        role_revision=developer.revision,
        provider_id=IDENTITY.provider_id,
        profile_id="profile.fixture",
    )
    project = fixture.project.model_copy(
        update={
            "enabled_role_ids": ("role.fixture", developer.role_id),
            "enabled_agent_ids": ("agent.fixture", developer_agent.agent_id),
        }
    )
    snapshot = ConfigurationSnapshot.model_validate(
        fixture.model_dump()
        | {
            "project": project.model_dump(),
            "roles": [fixture.roles[0].model_dump(), developer.model_dump()],
            "agents": [fixture.agents[0].model_dump(), developer_agent.model_dump()],
        }
    )
    cancellation = asyncio.Event()
    cancellation.set()
    outcome = await rig.adapter().execute(
        make_request(), snapshot, make_attempt(), cancellation=cancellation
    )
    result = result_of(outcome)
    assert result.outcome == "CANCELLED"
    assert result.error is not None and result.error.kind == "CANCELLATION"


async def test_preplanned_actions_are_refused(rig: Rig) -> None:
    rig.scenario()
    intent = ActionIntent(
        action_id="action.fixture",
        scope=SCOPE,
        step_id="step.fixture",
        attempt_id="attempt.fixture",
        agent_id="agent.fixture",
        snapshot_id="snapshot.fixture",
        operation="write_fixture",
        target="fixture://x",
        arguments_json="{}",
    )
    outcome = await rig.run(actions=(intent,))
    result = result_of(outcome)
    assert result.error is not None and result.error.kind == "INVALID_REQUEST"
    assert not rig.log.exists()


async def test_cancelled_before_start_launches_nothing(rig: Rig) -> None:
    rig.scenario()
    event = asyncio.Event()
    event.set()
    outcome = await rig.run(cancellation=event)
    result = result_of(outcome)
    assert result.outcome == "CANCELLED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "CANCELLATION"
    assert result.started_at is None and not rig.log.exists()


async def test_auth_file_replacement_after_preflight_prevents_adapter_spawn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.scenario()
    original_prepare = prepare_launch

    def prepare_then_add_auth_file(
        root: Path,
        profile_id: str,
        codex_binary: Path,
        **kwargs: Any,
    ) -> CodexLaunchSpec:
        launch = original_prepare(root, profile_id, codex_binary, **kwargs)
        auth_file = launch.layout.codex_home / "auth.json"
        auth_file.write_text("non-secret test marker (replaced)", encoding="ascii")
        auth_file.chmod(0o600)
        return launch

    monkeypatch.setattr(
        "agent_harness.providers.codex.adapter.prepare_launch", prepare_then_add_auth_file
    )
    outcome = await rig.run()
    result = result_of(outcome)

    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.effects == "NONE"
    assert not rig.pidfile.exists()
    assert not rig.log.exists()


async def test_unresolvable_workspace_is_refused_without_a_process(rig: Rig) -> None:
    rig.scenario()

    def broken(ref: str) -> Path:
        raise RuntimeError("secret detail")

    for resolver in (broken, lambda ref: Path("relative"), lambda ref: rig.tmp_path / "missing"):
        outcome = await rig.run(adapter=rig.adapter(workspace_resolver=resolver))
        result = result_of(outcome)
        assert result.error is not None and result.error.kind == "INVALID_REQUEST"
        assert "secret" not in result.error.message
        assert result.effects == "NONE"
    assert not rig.log.exists()


# ---- success path --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rate_limits",
    [
        {
            "rateLimits": {
                "planType": "team",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": True, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
        },
        {
            "rateLimits": {
                "planType": "unknown",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": False,
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 90},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "secondary": "malformed",
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "secondary": {"usedPercent": 90},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "ordinaryUsageAllowed": True,
            "rateLimitsByLimitId": {
                "secondary": {
                    "planType": "plus",
                    "primary": {"usedPercent": 95},
                    "credits": {"hasCredits": False, "unlimited": False},
                }
            },
        },
    ],
)
async def test_subscription_guard_preflight_blocks_before_thread(
    rig: Rig, rate_limits: dict[str, Any]
) -> None:
    rig.scenario(rate_limits=rate_limits)
    with pytest.raises(CodexSubscriptionGuardError) as refused:
        await rig.adapter().execute(make_request(), make_snapshot(), make_attempt())
    await rig.assert_server_gone()
    assert refused.value.code == "SUBSCRIPTION_GUARD_BLOCKED"
    assert refused.value.contained is True
    assert rig.methods()[-1] == "account/rateLimits/read"
    assert "thread/start" not in rig.methods() and "turn/start" not in rig.methods()
    assert_lock_free(rig)
    assert await scope_cgroup_empty(ScopeSettings(), UNIT) is True


async def test_subscription_guard_notification_interrupts_before_confirmation(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 90},
                        "credits": {"hasCredits": False, "unlimited": False},
                        "rateLimitReachedType": None,
                    }
                },
            },
            {"op": "complete", "status": "interrupted"},
        ]
    )
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "FAILED" and result.error is not None
    assert result.error.kind == "PROVIDER_FAILURE"
    assert result.error.native_code == "codex.subscription_guard_stop"
    methods = rig.methods()
    assert methods.index("turn/interrupt") < max(
        index for index, method in enumerate(methods) if method == "account/rateLimits/read"
    )
    assert methods.count("account/rateLimits/read") == 2


async def test_subscription_guard_latch_survives_later_healthy_notification(rig: Rig) -> None:
    healthy = {
        "planType": "plus",
        "primary": {"usedPercent": 10},
        "credits": {"hasCredits": False, "unlimited": False},
        "rateLimitReachedType": None,
    }
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        **healthy,
                        "primary": {"usedPercent": 100},
                    }
                },
            },
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {"rateLimits": healthy},
            },
            {"op": "complete", "status": "interrupted"},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED"
    assert result.error is not None and result.error.native_code == "codex.subscription_guard_stop"
    assert "confirmation reported a safe subscription window" in result.error.message
    assert "fake-account" not in result.error.message


@pytest.mark.parametrize(
    "notification_limits",
    [
        None,
        {"rateLimits": {"primary": {"usedPercent": "10"}}},
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": True, "unlimited": False},
            }
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": False, "unlimited": False},
                "spendControlReached": True,
            }
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 100},
                "credits": {"hasCredits": False, "unlimited": False},
                "rateLimitReachedType": None,
            }
        },
        {
            "rateLimits": {
                "planType": "plus",
                "primary": {"usedPercent": 10},
                "credits": {"hasCredits": False, "unlimited": False},
            },
            "rateLimitsByLimitId": {
                "extra": {
                    "primary": {"usedPercent": 92},
                    "credits": {"hasCredits": False, "unlimited": False},
                }
            },
        },
    ],
)
async def test_subscription_guard_rejects_unsafe_raw_notifications(
    rig: Rig, notification_limits: dict[str, Any] | None
) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": notification_limits,
            }
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED"
    assert result.error is not None
    assert result.error.native_code == "codex.subscription_guard_stop"


async def test_subscription_guard_allows_sparse_safe_notification_without_ordinary_flag(
    rig: Rig,
) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 20},
                        "credits": {"hasCredits": False, "unlimited": False},
                        "rateLimitReachedType": None,
                    }
                },
            },
            {"op": "complete", "status": "completed"},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "SUCCEEDED"
    assert "turn/interrupt" not in rig.methods()


_SPARSE_NOTIFICATION = {
    "primary": {"usedPercent": 10},
    "credits": {"hasCredits": False, "unlimited": False},
    "rateLimitReachedType": None,
}


async def test_subscription_guard_fills_null_notification_plan_from_session_account(
    rig: Rig,
) -> None:
    # Live Codex sends sparse rolling updates with planType null in a healthy Plus turn.
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {"rateLimits": {**_SPARSE_NOTIFICATION, "planType": None}},
            },
            {"op": "complete", "status": "completed"},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "SUCCEEDED"
    assert "turn/interrupt" not in rig.methods()


@pytest.mark.parametrize(
    ("account_plan", "notification_plan"),
    [(None, None), ("plus", "self_serve_business_usage_based")],
    ids=["no-plan-anywhere", "reported-metered-plan-wins"],
)
async def test_subscription_guard_stops_sparse_notification_without_a_safe_plan(
    rig: Rig, account_plan: str | None, notification_plan: str | None
) -> None:
    rig.scenario(
        account={"type": "chatgpt", "email": None, "planType": account_plan},
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {"rateLimits": {**_SPARSE_NOTIFICATION, "planType": notification_plan}},
            }
        ],
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED"
    assert result.error is not None
    assert result.error.native_code == "codex.subscription_guard_stop"


async def test_bucket_reached_notification_preserves_non_primary_classification(
    rig: Rig,
) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 20},
                        "credits": {"hasCredits": False, "unlimited": False},
                        "rateLimitReachedType": None,
                    },
                    "rateLimitsByLimitId": {
                        "extra": {
                            "planType": "plus",
                            "primary": {"usedPercent": 20},
                            "credits": {"hasCredits": False, "unlimited": False},
                            "rateLimitReachedType": "rate_limit_reached",
                        }
                    },
                },
            }
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.error.native_code == "codex.subscription_guard_stop"
    assert result.quota is None
    assert "a secondary limit reported reached" in result.error.message


async def test_malformed_reached_notification_is_not_verified_quota(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 20},
                        "credits": {"hasCredits": False, "unlimited": False},
                        "rateLimitReachedType": True,
                    }
                },
            }
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.quota is None


@pytest.mark.parametrize("confirmation_mode", ["error", "hang"])
async def test_subscription_guard_confirmation_failure_does_not_reopen_turn(
    rig: Rig, confirmation_mode: str
) -> None:
    rig.scenario(
        rate_limits_read_modes=["ok", confirmation_mode],
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 100},
                        "credits": {"hasCredits": False, "unlimited": False},
                    }
                },
            }
        ],
    )
    result = result_of(await rig.run(adapter=rig.adapter(interrupt_grace_seconds=0.25)))
    assert result.outcome == "FAILED"
    assert result.error is not None
    assert result.error.native_code == "codex.subscription_guard_stop"
    assert "confirmation was unavailable" in result.error.message
    assert rig.methods().count("account/rateLimits/read") == 2


async def test_guard_confirmation_is_unavailable_when_interrupt_uses_deadline(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {
                    "rateLimits": {
                        "planType": "plus",
                        "primary": {"usedPercent": 100},
                        "credits": {"hasCredits": False, "unlimited": False},
                    }
                },
            }
        ]
    )
    original_call = AppServerClient.call

    async def delayed_interrupt(
        client: AppServerClient[TerminationReport],
        method: str,
        params: Any = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        if method == "turn/interrupt":
            await asyncio.sleep(0.2)
        return await original_call(client, method, params, timeout=timeout)

    monkeypatch.setattr(AppServerClient, "call", delayed_interrupt)
    result = result_of(await rig.run(adapter=rig.adapter(interrupt_grace_seconds=0.1)))
    assert result.outcome == "FAILED"
    assert result.error is not None
    assert result.error.kind == "PROVIDER_FAILURE"
    assert result.error.native_code == "codex.subscription_guard_stop"
    assert "confirmation was unavailable" in result.error.message
    assert rig.methods().count("account/rateLimits/read") == 1


async def test_success_path_maps_events_result_and_wire_calls(rig: Rig) -> None:
    rig.scenario(
        turn=[
            *agent_message("the answer is 42"),
            {"op": "notify", "method": "item/agentMessage/delta", "params": {"delta": "x"}},
            {"op": "complete", "status": "completed"},
        ]
    )
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.error is None
    assert result.effects == "NONE" and result.process_terminated is True
    assert result.provider_session_ref == "thr-1"
    assert result.started_at is not None and result.finished_at is not None
    assert messages_of(outcome) == ["codex turn started", "the answer is 42"]
    events = outcome.exchange.events
    assert [event.sequence for event in events] == [0, 1, 2]
    terminal = events[-1].payload
    assert isinstance(terminal, ProviderTerminalPayload) and terminal.outcome == "SUCCEEDED"
    assert outcome.actions == () and outcome.policy_denials == ()

    assert rig.methods() == [
        "initialize",
        "initialized",
        "account/read",
        "config/read",
        "account/rateLimits/read",
        "thread/start",
        "turn/start",
    ]
    assert rig.params_of("account/read") == {"refreshToken": False}
    assert rig.params_of("account/rateLimits/read") == {
        "supportsLunaReserve": False,
        "excludeResetCreditDetails": True,
    }
    assert rig.params_of("config/read") == {"includeLayers": True, "cwd": str(rig.workspace)}
    assert rig.params_of("thread/start") == {
        "allowProviderModelFallback": False,
        "cwd": str(rig.workspace),
        "sandbox": "workspace-write",
        "approvalPolicy": "on-request",
        "approvalsReviewer": "user",
        "developerInstructions": "Write the answer into answer.txt",
        "model": "opaque-model",
    }
    turn_params = rig.params_of("turn/start")
    assert set(turn_params) == {"threadId", "input"}
    assert turn_params["threadId"] == "thr-1"
    assert [item["type"] for item in turn_params["input"]] == ["text"]


async def test_dispatch_handoff_encloses_actual_turn_start_send_and_ack(rig: Rig) -> None:
    rig.scenario(turn=[*agent_message("done"), {"op": "complete", "status": "completed"}])
    events: list[str] = []

    async def handoff(submit: Any) -> DispatchHandoffResult:
        assert "turn/start" not in rig.methods()
        events.append("handoff-entered")
        result = await submit()
        assert "turn/start" in rig.methods()
        events.append("turn-start-acknowledged")
        return DispatchHandoffResult(status="ACKNOWLEDGED", value=result)

    outcome = await rig.run(dispatch_handoff=handoff)

    assert result_of(outcome).outcome == "SUCCEEDED"
    assert events == ["handoff-entered", "turn-start-acknowledged"]


async def test_cancellation_after_turn_start_send_is_ambiguous(rig: Rig) -> None:
    rig.scenario(turn_start="hang")
    cancellation = asyncio.Event()

    async def handoff(submit: Any) -> DispatchHandoffResult:
        return DispatchHandoffResult(status="ACKNOWLEDGED", value=await submit())

    active = asyncio.create_task(rig.run(cancellation=cancellation, dispatch_handoff=handoff))
    await rig.wait_for_method("turn/start")
    cancellation.set()

    with pytest.raises(DispatchAmbiguous, match="entered"):
        await active


async def test_every_wire_message_passes_the_real_method_policy(rig: Rig) -> None:
    rig.scenario(turn=[*agent_message("done"), {"op": "complete", "status": "completed"}])
    await rig.run()
    sent = rig.client_messages()
    assert len(sent) == 7
    for message in sent:
        decision = method_policy.check_outgoing(message["method"], message.get("params"))
        assert decision.allowed, (message["method"], decision.reason)
    forbidden = method_policy.DENIED_CLIENT_METHODS | {"thread/resume", "config/value/write"}
    assert not forbidden & set(rig.methods())
    assert not any(
        method.startswith(method_policy.DENIED_METHOD_PREFIXES)
        for method in rig.methods()
        if method != "config/read"
    )


async def test_model_selection_is_optional_and_instructions_reach_the_thread(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "complete", "status": "completed"}])
    await rig.run(request=make_request(model_selection=None, instructions="line1\n  line2"))
    params = rig.params_of("thread/start")
    assert "model" not in params and params["developerInstructions"] == "line1\n  line2"


async def test_effect_items_make_a_successful_turn_complete(rig: Rig) -> None:
    command = command_item("completed", exitCode=3)
    change = {
        "type": "fileChange",
        "id": "fc-1",
        "status": "completed",
        "changes": [
            {"path": f"dir/file{n}.txt", "diff": "", "kind": {"type": "add"}} for n in range(10)
        ],
    }
    rig.scenario(
        turn=[
            {"op": "item", "phase": "started", "item": command_item("inProgress")},
            {"op": "item", "phase": "completed", "item": command},
            {"op": "item", "phase": "completed", "item": change},
            {"op": "complete", "status": "completed"},
        ]
    )
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.effects == "COMPLETE"
    summaries = messages_of(outcome)
    assert "command completed (exit 3)" in summaries
    assert not any("ls" == text for text in summaries)  # command text is never a progress event
    file_summary = next(text for text in summaries if text.startswith("file change"))
    assert "dir/file0.txt" in file_summary and "dir/file7.txt" in file_summary
    assert "dir/file8.txt" not in file_summary  # at most eight paths


async def test_declined_items_have_no_effect(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "item", "phase": "completed", "item": command_item("declined")},
            {"op": "complete", "status": "completed"},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "SUCCEEDED" and result.effects == "NONE"


async def test_unfinished_effect_item_makes_the_outcome_unknown(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "item", "phase": "started", "item": command_item("inProgress")},
            {"op": "complete", "status": "completed"},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
    assert result.finished_at is None
    assert result.error is not None and result.error.kind == "UNKNOWN_OUTCOME"


async def test_progress_is_bounded_in_count_and_size(rig: Rig) -> None:
    steps: list[dict[str, Any]] = []
    for index in range(20):
        steps += agent_message("x" * 50 + str(index), item_id=f"m{index}")
    steps += agent_message("y" * 5000, item_id="long")
    steps.append({"op": "complete", "status": "completed"})
    rig.scenario(turn=steps)
    outcome = await rig.run(
        adapter=rig.adapter(
            max_progress_events=6, max_progress_text_bytes=64, max_final_message_bytes=100
        )
    )
    messages = messages_of(outcome)
    assert len(messages) == 6
    assert messages[-2:] == ["further progress events omitted", "y" * 100]
    assert all(len(text.encode()) <= 64 for text in messages[:-1])
    assert result_of(outcome).outcome == "SUCCEEDED"

    rig.scenario(turn=[*agent_message("y" * 5000), {"op": "complete", "status": "completed"}])
    outcome = await rig.run(adapter=rig.adapter(max_progress_text_bytes=100))
    assert messages_of(outcome)[1] == "y" * 5000


def test_final_message_survives_progress_overflow(tmp_path: Path) -> None:
    adapter = Rig(tmp_path).adapter(max_progress_events=3)
    plan, store = live_invocation_store(tmp_path)
    session = _Session(plan.request)
    session.started_at = session.now()
    draft = _Outcome("SUCCEEDED")
    marker = "further progress events omitted"

    for text in ("first", "second", "third"):
        adapter._add_message(session, text)
    assert messages_of(adapter._finish(session, draft, None)) == ["first", marker, "third"]

    for text in ("fourth", "final answer", "   "):
        adapter._add_message(session, text)
    outcome = adapter._finish(session, draft, None)
    assert messages_of(outcome) == ["first", marker, "final answer"]
    store.record_response(plan.key, outcome)
    assert final_message(store.get_invocation(plan.key)) == "final answer"


def test_final_agent_message_uses_larger_utf8_budget(tmp_path: Path) -> None:
    adapter = Rig(tmp_path).adapter(max_progress_events=4, max_progress_text_bytes=17)
    session = _Session(make_request())
    session.started_at = session.now()
    draft = _Outcome("SUCCEEDED")
    text = "\u044f" * 20
    leading_spaces = " " * 17 + text
    adapter._on_item(session, agent_message(leading_spaces)[0]["item"], completed=True)
    assert messages_of(adapter._finish(session, draft, None)) == [leading_spaces]

    for index in range(5):
        item = agent_message(text, item_id=f"m{index}")[0]["item"]
        adapter._on_item(session, item, completed=True)
    assert messages_of(adapter._finish(session, draft, None)) == [
        text[:8],
        text[:8],
        "further progress events omitted",
        text,
    ]

    adapter._on_item(session, command_item("completed"), completed=True)
    assert messages_of(adapter._finish(session, draft, None)) == [
        text[:8],
        text[:8],
        "further progress events omitted",
        "command completed",
    ]


async def test_notifications_of_other_threads_and_turns_are_ignored(rig: Rig) -> None:
    other = {"type": "agentMessage", "id": "m", "text": "foreign"}
    rig.scenario(
        turn=[
            {
                "op": "notify",
                "method": "item/completed",
                "params": {"item": other, "threadId": "thr-9", "turnId": "turn-1"},
            },
            {
                "op": "notify",
                "method": "turn/completed",
                "params": {
                    "threadId": "thr-9",
                    "turn": {"id": "turn-1", "items": [], "status": "failed"},
                },
            },
            {
                "op": "notify",
                "method": "item/completed",
                "params": {"item": other, "threadId": "thr-1", "turnId": "turn-9"},
            },
            {"op": "complete", "status": "completed"},
        ]
    )
    outcome = await rig.run()
    assert result_of(outcome).outcome == "SUCCEEDED"
    assert messages_of(outcome) == ["codex turn started"]


# ---- refusals before any thread ------------------------------------------------------------


@pytest.mark.parametrize("layers", ["project", "extra_user"])
async def test_unexpected_config_layer_refuses_before_a_thread(rig: Rig, layers: str) -> None:
    rig.scenario(layers=layers)
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.error.native_code == "codex.config_layer_refused"
    assert result.started_at is None and result.provider_session_ref is None
    assert result.process_terminated is True
    assert rig.methods() == ["initialize", "initialized", "account/read", "config/read"]


async def test_config_warning_does_not_refuse_before_turn_start(rig: Rig) -> None:
    summary = "loaded a project config the fixture must not echo"
    foreign_path = "/workspace/.codex/config.toml"
    rig.scenario(
        notify_before_turn=[
            {
                "method": "configWarning",
                "params": {"summary": summary, "path": foreign_path, "details": "project layer"},
            }
        ],
        turn=[{"op": "complete", "status": "completed"}],
    )
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.effects == "NONE"
    assert "turn/start" in rig.methods()
    encoded = json.dumps(outcome.model_dump(mode="json"))
    assert summary not in encoded
    assert foreign_path not in encoded
    assert "project layer" not in encoded


async def test_generic_warning_does_not_refuse_before_turn_start(rig: Rig) -> None:
    message = "helper PATH aliases are not available in this home"
    rig.scenario(
        notify_before_turn=[{"method": "warning", "params": {"message": message}}],
        turn=[{"op": "complete", "status": "completed"}],
    )
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.effects == "NONE"
    assert "turn/start" in rig.methods()
    encoded = json.dumps(outcome.model_dump(mode="json"))
    assert message not in encoded


@pytest.mark.parametrize(
    "user_agent",
    [
        "codex_cli_rs/0.0.0-fake (Linux; x86_64) terminal",
        "codex_cli_rs/9.9.9-other (Linux; x86_64) terminal",
        "codex_cli_rs (no version)",
        "fake/0",
        "",
        None,
    ],
)
async def test_any_or_unreadable_cli_version_proceeds(rig: Rig, user_agent: str | None) -> None:
    # The CLI version is observed for audit only; it is never compared with a constant.
    rig.scenario(user_agent=user_agent, turn=[{"op": "complete", "status": "completed"}])
    assert result_of(await rig.run()).outcome == "SUCCEEDED"


async def test_initialize_user_agent_version_is_retained_on_the_result(rig: Rig) -> None:
    user_agent = "codex_cli_rs/9.8.7-retain (fixture; not stored)"
    rig.scenario(user_agent=user_agent, turn=[{"op": "complete", "status": "completed"}])
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.observed_cli_version == "9.8.7-retain"
    dumped = outcome.model_dump(mode="json")
    assert dumped["exchange"]["result"]["observed_cli_version"] == "9.8.7-retain"
    encoded = json.dumps(dumped)
    assert "codex_cli_rs/9.8.7-retain" not in encoded
    assert "fixture; not stored" not in encoded


def test_identity_constants_are_shared_from_the_identity_module() -> None:
    from agent_harness.providers.codex import identity

    assert identity.IDENTITY is IDENTITY
    assert identity.IDENTITY.provider_id == identity.PROVIDER_ID == "provider.codex"
    assert identity.IDENTITY.adapter_id == identity.ADAPTER_ID
    assert identity.IDENTITY.adapter_version == identity.ADAPTER_VERSION
    assert identity.IDENTITY.provider_version is None


@pytest.mark.parametrize(
    ("account", "requires_auth", "kind", "code"),
    [
        ({"type": "apiKey"}, False, "INVALID_REQUEST", "codex.account_apiKey"),
        ({"type": "amazonBedrock"}, False, "INVALID_REQUEST", "codex.account_amazonBedrock"),
        ({"type": "gcp"}, False, "INVALID_REQUEST", "codex.account_gcp"),
        ({"type": "somethingNew"}, False, "INVALID_REQUEST", "codex.account_somethingNew"),
        ({"type": "weird type!"}, False, "INVALID_REQUEST", "codex.account_unrecognized"),
        (None, True, "AUTHENTICATION", "codex.account_missing"),
        (None, False, "AUTHENTICATION", "codex.account_missing"),
    ],
)
async def test_non_chatgpt_account_is_refused_before_config_and_thread(
    rig: Rig, account: dict[str, Any] | None, requires_auth: bool, kind: str, code: str
) -> None:
    rig.scenario(account=account, requires_auth=requires_auth)
    outcome = await rig.run()
    result = result_of(outcome)
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == kind
    assert result.error.native_code == code
    assert "thread/start" not in rig.methods() and "turn/start" not in rig.methods()
    assert rig.methods() == ["initialize", "initialized", "account/read"]


async def test_billing_refusal_names_the_reason(rig: Rig) -> None:
    rig.scenario(account={"type": "apiKey"})
    result = result_of(await rig.run())
    assert result.error is not None
    assert "billing" in result.error.message and "subscription" in result.error.message


@pytest.mark.parametrize(
    "effective",
    [
        {"sandbox": {"type": "dangerFullAccess"}},
        {"sandbox": {"type": "workspaceWrite", "networkAccess": True}},
        {"sandbox": None},
        {"sandbox": {**FAKE_SANDBOX, "writableRoots": ["/etc"]}},
        {"sandbox": {**FAKE_SANDBOX, "writableRoots": "/workspace"}},
        {"sandbox": {**FAKE_SANDBOX, "excludeSlashTmp": False}},
        {"sandbox": {**FAKE_SANDBOX, "excludeTmpdirEnvVar": False}},
        {"sandbox": {**FAKE_SANDBOX, "excludeSlashTmp": "true"}},
        {"sandbox": {**FAKE_SANDBOX, "excludeTmpdirEnvVar": 1}},
        {"sandbox": {"type": "workspaceWrite", "networkAccess": False}},
        {"sandbox": {**{k: v for k, v in FAKE_SANDBOX.items() if k != "excludeSlashTmp"}}},
        {"sandbox": {**{k: v for k, v in FAKE_SANDBOX.items() if k != "excludeTmpdirEnvVar"}}},
        {"approvalPolicy": "never"},
        {"approvalsReviewer": "auto_review"},
        {"cwd": "/somewhere/else"},
    ],
)
async def test_effective_thread_settings_must_match(rig: Rig, effective: dict[str, Any]) -> None:
    rig.scenario(effective=effective)
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None
    assert result.error.native_code == "codex.effective_settings_mismatch"
    assert result.provider_session_ref == "thr-1"  # the thread exists, no turn was started
    assert "turn/start" not in rig.methods()


async def test_session_binding_is_durable_before_turn_start(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.scenario(turn=[{"op": "complete", "status": "completed"}])
    observed: list[str] = []

    class Journal:
        async def bind_provider_session(self, provider_session_ref: str) -> str:
            assert "thread/start" in rig.methods()
            assert "turn/start" not in rig.methods()
            observed.append(provider_session_ref)
            return provider_session_ref

    result = result_of(await rig.run(session_binding_journal=Journal()))
    assert result.outcome == "SUCCEEDED"
    assert observed == ["thr-1"]
    assert "turn/start" in rig.methods()


async def test_session_binding_failure_never_starts_turn(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    class Journal:
        async def bind_provider_session(self, provider_session_ref: str) -> str:
            assert provider_session_ref == "thr-1"
            raise OSError("durable binding unavailable")

    result = result_of(await rig.run(session_binding_journal=Journal()))
    assert result.outcome == "FAILED"
    assert "thread/start" in rig.methods()
    assert "turn/start" not in rig.methods()


@pytest.mark.parametrize("roots", [None, [], "workspace"])
async def test_hardened_sandbox_echo_is_accepted(rig: Rig, roots: Any) -> None:
    sandbox: dict[str, Any] = dict(FAKE_SANDBOX)
    if roots is not None:
        sandbox["writableRoots"] = [str(rig.workspace)] if roots == "workspace" else roots
    rig.scenario(effective={"sandbox": sandbox}, turn=[{"op": "complete", "status": "completed"}])
    result = result_of(await rig.run())
    assert result.outcome == "SUCCEEDED"


# ---- approvals -----------------------------------------------------------------------------


def expected_action_id(server_id: str) -> str:
    key = json.dumps(server_id)
    digest = hashlib.sha256(f"request.fixture\x00{key}".encode()).hexdigest()
    return f"action.codex-{digest[:32]}"


async def test_allowed_command_approval_answers_accept_and_records_the_action(rig: Rig) -> None:
    rig.scenario(
        turn=approval_turn(
            COMMAND_APPROVAL,
            "completed",
            {"command": "make test", "cwd": str(rig.workspace), "reason": "run the suite"},
        )
    )
    seen: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        seen.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer)
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.effects == "COMPLETE"
    assert rig.answers() == {"srv-1": {"decision": "accept"}}
    assert len(seen) == 1
    intent = seen[0]
    assert intent.action_id == expected_action_id("srv-1")
    assert intent.operation == "codex.command_execution.approve"
    assert intent.target == "make test"
    assert intent.scope == SCOPE and intent.step_id == "step.fixture"
    assert intent.attempt_id == "attempt.fixture" and intent.agent_id == "agent.fixture"
    assert intent.snapshot_id == "snapshot.fixture"
    arguments = json.loads(intent.arguments_json)
    assert arguments == {
        "itemId": "cmd-1",
        "command": "make test",
        "cwd": str(rig.workspace),
        "reason": "run the suite",
        "kind": "command",
    }
    (record,) = outcome.actions
    assert record.intent == intent and record.outcome == "SUCCEEDED"
    assert record.dispatched_at is not None and record.finished_at is not None
    assert outcome.policy_denials == ()


async def test_denied_approval_answers_the_client_decline(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined", {"command": "rm -rf x"}))
    outcome = await rig.run(authorizer=deny)
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.effects == "NONE"
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    (record,) = outcome.actions
    assert record.outcome == "FAILED" and record.dispatched_at is None
    assert outcome.policy_denials == ("POLICY_DENIED",)


async def test_missing_authorizer_declines(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    outcome = await rig.run()
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_ABSENT",)
    assert outcome.actions[0].outcome == "FAILED"


async def test_authorizer_error_declines(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))

    async def broken(intent: ActionIntent) -> ActionPolicyDecision:
        raise RuntimeError("policy backend down")

    outcome = await rig.run(authorizer=broken)
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_ERROR",)
    assert "policy backend" not in outcome.model_dump_json()


async def test_authorizer_timeout_declines_and_does_not_leak_the_task(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hang(intent: ActionIntent) -> ActionPolicyDecision:
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        raise AssertionError("unreachable")

    outcome = await rig.run(adapter=rig.adapter(approval_timeout_seconds=0.3), authorizer=hang)
    assert started.is_set() and cancelled.is_set()
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_ERROR",)
    assert result_of(outcome).outcome == "SUCCEEDED"


async def test_malformed_authorizer_decision_declines(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))

    class Fake:
        allowed = True
        reason = "looks allowed but is not an ActionPolicyDecision"

    async def sloppy(intent: ActionIntent) -> Any:
        return Fake()

    outcome = await rig.run(authorizer=sloppy)
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_MALFORMED",)


async def test_file_change_approval_accepts_only_plain_accept_and_binds_the_change_set(
    rig: Rig,
) -> None:
    change_item = {
        "type": "fileChange",
        "id": "fc-1",
        "status": "inProgress",
        "changes": [
            {"path": f"src/f{n}.py", "diff": "secret diff", "kind": {"type": "update"}}
            for n in range(25)
        ]
        + [{"path": "new.txt", "diff": "", "kind": {"type": "add"}}],
    }
    rig.scenario(
        turn=[
            {"op": "item", "phase": "started", "item": change_item},
            *approval_turn(FILE_APPROVAL, "completed", {"reason": "write"}, "file"),
        ]
    )
    outcome = await rig.run(authorizer=allow)
    assert rig.answers() == {"srv-1": {"decision": "accept"}}
    (record,) = outcome.actions
    assert record.intent.operation == "codex.file_change.approve"
    assert record.intent.target == "item:fc-1"
    arguments = json.loads(record.intent.arguments_json)
    assert arguments["changesObserved"] is True and arguments["changeCount"] == 26
    assert len(arguments["changes"]) == 20  # bounded
    assert arguments["changes"][0] == {"path": "src/f0.py", "kind": "update"}
    assert "secret diff" not in record.intent.arguments_json
    assert record.outcome == "SUCCEEDED"


async def test_file_change_approval_without_an_observed_change_set_says_so(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(FILE_APPROVAL, "completed", {}, "file"))
    outcome = await rig.run(authorizer=allow)
    arguments = json.loads(outcome.actions[0].intent.arguments_json)
    assert arguments["changesObserved"] is False and "changes" not in arguments


async def test_file_change_grant_root_is_declined_without_asking(rig: Rig) -> None:
    rig.scenario(
        turn=approval_turn(
            FILE_APPROVAL, "declined", {"grantRoot": "/etc", "reason": "write"}, "file"
        )
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer)
    assert calls == []
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[FILE_APPROVAL]}
    (record,) = outcome.actions
    assert record.outcome == "FAILED" and record.intent.target == "/etc"
    assert json.loads(record.intent.arguments_json)["grantRoot"] == "/etc"
    assert outcome.policy_denials == ("POLICY_DENIED",)


@pytest.mark.parametrize("kind", ["writeStdin", "other", 7, ""])
async def test_command_approval_of_a_non_command_kind_is_declined_without_asking(
    rig: Rig, kind: Any
) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined", {"command": "x", "kind": kind}))
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer)
    assert calls == []
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_DENIED",)
    assert json.loads(outcome.actions[0].intent.arguments_json)["kind"] == kind


@pytest.mark.parametrize("params_kind", [{}, {"kind": None}, {"kind": "command"}])
async def test_command_intent_carries_kind_and_environment_id(
    rig: Rig, params_kind: dict[str, Any]
) -> None:
    rig.scenario(
        turn=approval_turn(
            COMMAND_APPROVAL,
            "completed",
            {"command": "ls", "environmentId": "env-9", **params_kind},
        )
    )
    outcome = await rig.run(authorizer=allow)
    assert rig.answers() == {"srv-1": {"decision": "accept"}}
    arguments = json.loads(outcome.actions[0].intent.arguments_json)
    assert arguments["kind"] == "command" and arguments["environmentId"] == "env-9"


async def test_accept_is_withheld_when_the_server_does_not_offer_it(rig: Rig) -> None:
    rig.scenario(
        turn=approval_turn(
            COMMAND_APPROVAL, "declined", {"command": "ls", "availableDecisions": ["decline"]}
        )
    )
    outcome = await rig.run(authorizer=allow)
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_MALFORMED",)


async def test_permissions_approval_grants_exactly_what_was_requested(rig: Rig) -> None:
    requested = {
        "fileSystem": {"write": ["/tmp/x"]},
        "network": {"enabled": True},
        "scope": "session",
        "unexpected": {"all": True},
    }
    rig.scenario(
        turn=[
            {
                "op": "server_request",
                "id": "srv-1",
                "method": PERMISSIONS_APPROVAL,
                "params": {"itemId": "perm-1", "cwd": "/w", "permissions": requested},
            },
            {"op": "await_reply", "id": "srv-1"},
            {"op": "complete", "status": "completed"},
        ]
    )
    outcome = await rig.run(authorizer=allow)
    assert rig.answers() == {
        "srv-1": {
            "permissions": {"fileSystem": {"write": ["/tmp/x"]}, "network": {"enabled": True}}
        }
    }
    (record,) = outcome.actions
    assert record.intent.operation == "codex.permissions.approve"
    assert record.outcome == "SUCCEEDED"
    assert json.loads(record.intent.arguments_json)["permissions"] == requested


async def test_permissions_denial_grants_nothing(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {
                "op": "server_request",
                "id": "srv-1",
                "method": PERMISSIONS_APPROVAL,
                "params": {"itemId": "perm-1", "cwd": "/w", "permissions": {"network": {}}},
            },
            {"op": "await_reply", "id": "srv-1"},
            {"op": "complete", "status": "completed"},
        ]
    )
    await rig.run(authorizer=deny)
    assert rig.answers() == {"srv-1": {"permissions": {}}}


@pytest.mark.parametrize(
    "method", ["applyPatchApproval", "execCommandApproval", "mcpServer/elicitation/request"]
)
async def test_other_server_requests_get_the_client_default_and_skip_the_authorizer(
    rig: Rig, method: str
) -> None:
    rig.scenario(
        turn=[
            {"op": "server_request", "id": "srv-1", "method": method, "params": {}},
            {"op": "await_reply", "id": "srv-1"},
            {"op": "complete", "status": "completed"},
        ]
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer)
    assert calls == [] and outcome.actions == ()
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[method]}


async def test_unlisted_server_request_is_a_jsonrpc_error(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "server_request", "id": "srv-1", "method": "item/tool/call", "params": {}},
            {"op": "await_reply", "id": "srv-1"},
            {"op": "complete", "status": "completed"},
        ]
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    await rig.run(authorizer=authorizer)
    assert calls == []
    answer = rig.answers()["srv-1"]
    assert isinstance(answer, dict) and "code" in answer


@pytest.mark.parametrize(
    "params",
    [
        {"itemId": "cmd-1", "threadId": "thr-other"},
        {"itemId": "cmd-1", "turnId": "turn-other"},
        {"itemId": ""},
        {"itemId": 7},
    ],
)
async def test_approval_for_a_foreign_thread_turn_or_item_is_declined_unrecorded(
    rig: Rig, params: dict[str, Any]
) -> None:
    rig.scenario(
        turn=[
            {
                "op": "server_request",
                "id": "srv-1",
                "method": COMMAND_APPROVAL,
                "params": params,
            },
            {"op": "await_reply", "id": "srv-1"},
            {"op": "complete", "status": "completed"},
        ]
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer)
    assert calls == [] and outcome.actions == ()
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}


async def test_duplicate_server_request_id_is_declined_without_a_second_record(rig: Rig) -> None:
    request = {"itemId": "cmd-1", "command": "ls"}
    rig.scenario(
        turn=[
            {"op": "server_request", "id": "srv-1", "method": COMMAND_APPROVAL, "params": request},
            {"op": "await_reply", "id": "srv-1"},
            {"op": "server_request", "id": "srv-1", "method": COMMAND_APPROVAL, "params": request},
            {"op": "sleep", "seconds": 0.3},
            {"op": "item", "phase": "completed", "item": command_item("completed")},
            {"op": "complete", "status": "completed"},
        ]
    )
    outcome = await rig.run(authorizer=allow)
    assert len(outcome.actions) == 1
    lines = [m for m in rig.received() if "method" not in m]
    assert [line["result"] for line in lines] == [
        {"decision": "accept"},
        DECLINE_RESULTS[COMMAND_APPROVAL],
    ]


async def test_oversized_approval_arguments_are_declined_without_asking(rig: Rig) -> None:
    rig.scenario(
        turn=approval_turn(COMMAND_APPROVAL, "declined", {"command": "echo " + "x" * 3000})
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(
        adapter=rig.adapter(max_action_argument_bytes=512), authorizer=authorizer
    )
    assert calls == []
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    assert outcome.policy_denials == ("POLICY_MALFORMED",)
    assert json.loads(outcome.actions[0].intent.arguments_json) == {
        "argumentsOmitted": True,
        "itemId": "cmd-1",
    }


async def test_approved_item_that_never_finishes_is_an_unknown_action(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {
                "op": "server_request",
                "id": "srv-1",
                "method": COMMAND_APPROVAL,
                "params": {"itemId": "cmd-1", "command": "sleep 99"},
            },
            {"op": "await_reply", "id": "srv-1"},
            {"op": "wait_interrupt"},
        ]
    )
    outcome = await rig.run(request=make_request(timeout_seconds=1), authorizer=allow)
    result = result_of(outcome)
    assert result.error is not None and result.error.kind == "TIMEOUT"
    assert result.effects == "UNKNOWN"
    (record,) = outcome.actions
    assert record.outcome == "UNKNOWN" and record.dispatched_at is not None


async def test_approval_arriving_during_stop_is_declined_and_cancelled(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "wait_interrupt"},
            {
                "op": "server_request",
                "id": "srv-1",
                "method": COMMAND_APPROVAL,
                "params": {"itemId": "cmd-1", "command": "ls"},
            },
            {"op": "await_reply", "id": "srv-1", "timeout": 3},
            {"op": "complete", "status": "interrupted"},
        ],
        on_interrupt="ignore",
    )
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(
        adapter=rig.adapter(interrupt_grace_seconds=3.0),
        request=make_request(timeout_seconds=1),
        authorizer=authorizer,
    )
    assert calls == []
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    (record,) = outcome.actions
    assert record.outcome == "CANCELLED"
    assert outcome.policy_denials == ("POLICY_CANCELLED",)


@pytest.mark.parametrize(
    ("method", "schema_name"),
    [
        (COMMAND_APPROVAL, "CommandExecutionRequestApprovalResponse"),
        (FILE_APPROVAL, "FileChangeRequestApprovalResponse"),
        (PERMISSIONS_APPROVAL, "PermissionsRequestApprovalResponse"),
    ],
)
async def test_wire_answers_validate_against_the_generated_response_schemas(
    rig: Rig, method: str, schema_name: str
) -> None:
    schema = _load_response_schema(schema_name)
    params: dict[str, Any] = {"itemId": "cmd-1", "command": "ls", "cwd": "/w"}
    if method == PERMISSIONS_APPROVAL:
        params["permissions"] = {"network": {"enabled": True}}
    for authorizer in (allow, deny):
        rig.log.unlink(missing_ok=True)
        rig.scenario(
            turn=[
                {"op": "server_request", "id": "srv-1", "method": method, "params": params},
                {"op": "await_reply", "id": "srv-1"},
                {"op": "complete", "status": "completed"},
            ]
        )
        await rig.run(authorizer=authorizer)
        assert schema_valid(rig.answers()["srv-1"], schema, schema)


# ---- live action journal hook --------------------------------------------------------------


class RecordingJournal:
    """ActionJournal double that records every call in order and can fail on demand."""

    def __init__(self, *, fail_intent: bool = False, fail_decision: bool = False) -> None:
        self.fail_intent = fail_intent
        self.fail_decision = fail_decision
        self.events: list[tuple[str, ActionIntent, LiveActionDecision | None]] = []

    async def record_intent(self, intent: ActionIntent) -> None:
        if self.fail_intent:
            raise OSError("journal unavailable")
        self.events.append(("intent", intent, None))

    async def record_decision(self, intent: ActionIntent, decision: LiveActionDecision) -> None:
        if self.fail_decision:
            raise OSError("journal unavailable")
        self.events.append(("decision", intent, decision))

    def decisions(self) -> list[LiveActionDecision]:
        return [d for kind, _, d in self.events if kind == "decision" and d is not None]


def wire_answer_json(rig: Rig, key: str = "srv-1") -> str:
    return json.dumps(rig.answers()[key], ensure_ascii=True, sort_keys=True)


async def test_journal_sees_the_intent_before_the_authorizer_and_the_decision_after(
    rig: Rig,
) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "completed", {"command": "make test"}))
    journal = RecordingJournal()
    seen_before_decision: list[int] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        seen_before_decision.append(len(journal.events))
        return ActionPolicyDecision(allowed=True, reason="fine")

    outcome = await rig.run(authorizer=authorizer, action_journal=journal)
    assert seen_before_decision == [1]  # the intent row existed before the authorizer ran
    assert [kind for kind, _, _ in journal.events] == ["intent", "decision"]
    (record,) = outcome.actions
    assert journal.events[0][1] == record.intent == journal.events[1][1]
    (decision,) = journal.decisions()
    assert decision.source == "AUTHORIZER" and decision.allowed is True
    assert decision.reason == "fine"
    assert decision.answer_json == wire_answer_json(rig) == '{"decision": "accept"}'
    assert record.outcome == "SUCCEEDED"


async def test_authorizer_denial_is_journaled_with_the_decline_sent(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined", {"command": "rm -rf x"}))
    journal = RecordingJournal()
    await rig.run(authorizer=deny, action_journal=journal)
    (decision,) = journal.decisions()
    assert decision.source == "AUTHORIZER" and decision.allowed is False
    assert decision.reason == "test deny"
    assert decision.answer_json == wire_answer_json(rig)
    assert json.loads(decision.answer_json) == DECLINE_RESULTS[COMMAND_APPROVAL]


async def test_oversized_intent_is_journaled_and_adapter_declined(rig: Rig) -> None:
    rig.scenario(
        turn=approval_turn(COMMAND_APPROVAL, "declined", {"command": "echo " + "x" * 3000})
    )
    journal = RecordingJournal()
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(
        adapter=rig.adapter(max_action_argument_bytes=512),
        authorizer=authorizer,
        action_journal=journal,
    )
    assert calls == []
    assert [kind for kind, _, _ in journal.events] == ["intent", "decision"]
    assert journal.events[0][1] == outcome.actions[0].intent
    (decision,) = journal.decisions()
    assert decision.source == "ADAPTER_DECLINED" and decision.allowed is False
    assert decision.answer_json == wire_answer_json(rig)


@pytest.mark.parametrize(
    ("method", "params", "item_type"),
    [
        (COMMAND_APPROVAL, {"command": "x", "kind": "writeStdin"}, "command"),
        (FILE_APPROVAL, {"grantRoot": "/etc"}, "file"),
    ],
)
async def test_never_approvable_intent_is_journaled_and_adapter_declined(
    rig: Rig, method: str, params: dict[str, Any], item_type: str
) -> None:
    rig.scenario(turn=approval_turn(method, "declined", params, item_type))
    journal = RecordingJournal()
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    await rig.run(authorizer=authorizer, action_journal=journal)
    assert calls == []
    assert [kind for kind, _, _ in journal.events] == ["intent", "decision"]
    (decision,) = journal.decisions()
    assert decision.source == "ADAPTER_DECLINED" and decision.allowed is False
    assert decision.answer_json == wire_answer_json(rig)


async def test_missing_authorizer_is_journaled_as_an_adapter_decline(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    journal = RecordingJournal()
    await rig.run(action_journal=journal)
    (decision,) = journal.decisions()
    assert decision.source == "ADAPTER_DECLINED" and "POLICY_ABSENT" in decision.reason
    assert decision.answer_json == wire_answer_json(rig)


async def test_post_stop_intent_is_journaled_and_adapter_declined(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "wait_interrupt"},
            {
                "op": "server_request",
                "id": "srv-1",
                "method": COMMAND_APPROVAL,
                "params": {"itemId": "cmd-1", "command": "ls"},
            },
            {"op": "await_reply", "id": "srv-1", "timeout": 3},
            {"op": "complete", "status": "interrupted"},
        ],
        on_interrupt="ignore",
    )
    journal = RecordingJournal()
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(
        adapter=rig.adapter(interrupt_grace_seconds=3.0),
        request=make_request(timeout_seconds=1),
        authorizer=authorizer,
        action_journal=journal,
    )
    assert calls == []
    assert [kind for kind, _, _ in journal.events] == ["intent", "decision"]
    (decision,) = journal.decisions()
    assert decision.source == "ADAPTER_DECLINED" and "stop" in decision.reason
    assert decision.answer_json == wire_answer_json(rig)
    assert outcome.actions[0].outcome == "CANCELLED"


async def test_allow_without_a_buildable_accept_answer_is_journaled_as_the_decline_sent(
    rig: Rig,
) -> None:
    rig.scenario(
        turn=approval_turn(
            COMMAND_APPROVAL, "declined", {"command": "ls", "availableDecisions": ["decline"]}
        )
    )
    journal = RecordingJournal()
    outcome = await rig.run(authorizer=allow, action_journal=journal)
    (decision,) = journal.decisions()
    assert decision.allowed is False and decision.source == "ADAPTER_DECLINED"
    assert json.loads(decision.answer_json) == DECLINE_RESULTS[COMMAND_APPROVAL]
    assert decision.answer_json == wire_answer_json(rig)
    assert outcome.policy_denials == ("POLICY_MALFORMED",)


async def test_intent_journal_failure_declines_the_request_without_asking(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    journal = RecordingJournal(fail_intent=True)
    calls: list[ActionIntent] = []

    async def authorizer(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="ok")

    outcome = await rig.run(authorizer=authorizer, action_journal=journal)
    assert calls == [] and journal.events == []
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    # An unjournaled intent is not part of the response, so the receipt stays recordable.
    assert outcome.actions == ()
    assert result_of(outcome).effects == "NONE"


async def test_decision_journal_failure_turns_an_allow_into_the_decline_sent(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    journal = RecordingJournal(fail_decision=True)
    outcome = await rig.run(authorizer=allow, action_journal=journal)
    assert [kind for kind, _, _ in journal.events] == ["intent"]
    assert rig.answers() == {"srv-1": DECLINE_RESULTS[COMMAND_APPROVAL]}
    (record,) = outcome.actions
    assert record.outcome == "FAILED" and record.dispatched_at is None
    assert outcome.policy_denials == ("POLICY_ERROR",)


async def test_calls_without_a_journal_behave_as_before(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "completed", {"command": "ls"}))
    outcome = await rig.run(authorizer=allow, action_journal=None)
    assert rig.answers() == {"srv-1": {"decision": "accept"}}
    assert outcome.actions[0].outcome == "SUCCEEDED"


def live_invocation_store(tmp_path: Path) -> tuple[ProviderInvocationPlan, Any]:
    snapshot = make_snapshot()
    step = StepRecord(
        step_id="step.fixture",
        scope=SCOPE,
        description="Live step",
        agent_id="agent.fixture",
        created_at=NOW,
        updated_at=NOW,
    )
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id=SCOPE.task_id,
            project_id=SCOPE.project_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Live journal",
            created_at=NOW,
            updated_at=NOW,
        ),
        run=RunRecord(
            scope=SCOPE,
            snapshot_id=snapshot.snapshot_id,
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        ),
        steps=(step,),
        attempts=(make_attempt(),),
    )
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    execution.write_run_bundle(ExecutionWriteRequest(write_id="write.live", bundle=bundle))
    store = SQLiteProviderInvocationStore(tmp_path / "live.sqlite", execution, format_version=2)
    plan = ProviderInvocationPlan(request=make_request(), live_actions="PROVIDER_REQUESTED")
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    return plan, store


async def test_adapter_journals_into_the_store_and_its_receipt_is_recordable(
    rig: Rig, tmp_path: Path
) -> None:
    plan, store = live_invocation_store(tmp_path)
    rig.scenario(
        turn=[
            {
                "op": "server_request",
                "id": "srv-1",
                "method": COMMAND_APPROVAL,
                "params": {"itemId": "cmd-1", "command": "make test"},
            },
            {"op": "await_reply", "id": "srv-1"},
            {
                "op": "server_request",
                "id": "srv-2",
                "method": COMMAND_APPROVAL,
                "params": {"itemId": "cmd-2", "command": "x", "kind": "writeStdin"},
            },
            {"op": "await_reply", "id": "srv-2"},
            {"op": "item", "phase": "completed", "item": command_item("completed", exitCode=0)},
            {"op": "complete", "status": "completed"},
        ]
    )
    journal = InvocationActionJournal(store, plan.key)
    adapter = rig.adapter()
    typed: JournalingProviderAdapter = adapter  # the Codex adapter satisfies the protocol
    assert typed is adapter
    outcome = await rig.run(adapter=adapter, authorizer=allow, action_journal=journal)
    rows = store.get_live_actions(plan.key)
    assert [(r.sequence, r.kind, r.intent.action_id) for r in rows] == [
        (1, "INTENT", expected_action_id("srv-1")),
        (2, "DECISION", expected_action_id("srv-1")),
        (3, "INTENT", expected_action_id("srv-2")),
        (4, "DECISION", expected_action_id("srv-2")),
    ]
    sent = [r.decision for r in rows if r.decision is not None]
    assert [d.answer_json for d in sent] == [
        wire_answer_json(rig, "srv-1"),
        wire_answer_json(rig, "srv-2"),
    ]
    assert [d.source for d in sent] == ["AUTHORIZER", "ADAPTER_DECLINED"]
    assert [a.intent.action_id for a in outcome.actions] == [
        expected_action_id("srv-1"),
        expected_action_id("srv-2"),
    ]
    receipt = store.record_response(plan.key, outcome)
    assert receipt.response == outcome


# ---- timeout and cancellation --------------------------------------------------------------


def interrupts(rig: Rig) -> list[dict[str, Any]]:
    return [m for m in rig.client_messages() if m["method"] == "turn/interrupt"]


async def test_timeout_interrupts_once_and_reports_a_known_timeout(rig: Rig) -> None:
    rig.scenario(turn=[*agent_message("working"), {"op": "wait_interrupt"}])
    outcome = await rig.run(request=make_request(timeout_seconds=1))
    result = result_of(outcome)
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "TIMEOUT"
    assert result.started_at is not None and result.finished_at is not None
    assert result.process_terminated is True and result.provider_session_ref == "thr-1"
    (interrupt,) = interrupts(rig)
    assert interrupt["params"] == {"threadId": "thr-1", "turnId": "turn-1"}
    assert messages_of(outcome) == ["codex turn started", "working"]


async def test_cancellation_interrupts_once_and_reports_cancelled(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "wait_interrupt"}])
    event = asyncio.Event()
    task = asyncio.create_task(rig.run(cancellation=event))
    await rig.wait_for_method("turn/start")
    await asyncio.sleep(0.1)
    event.set()
    outcome = await asyncio.wait_for(task, 10)
    result = result_of(outcome)
    assert result.outcome == "CANCELLED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "CANCELLATION"
    assert len(interrupts(rig)) == 1 and result.process_terminated is True


async def test_interrupted_turn_with_effect_items_has_unknown_effects(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "item", "phase": "started", "item": command_item("inProgress")},
            {"op": "wait_interrupt"},
        ]
    )
    result = result_of(await rig.run(request=make_request(timeout_seconds=1)))
    assert result.outcome == "FAILED" and result.effects == "UNKNOWN"
    assert result.error is not None and result.error.kind == "TIMEOUT"


async def test_ignored_interrupt_is_torn_down_after_the_grace(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "wait_interrupt"}, {"op": "hang"}], on_interrupt="ignore")
    started = time.monotonic()
    outcome = await rig.run(
        adapter=rig.adapter(interrupt_grace_seconds=0.5),
        request=make_request(timeout_seconds=1),
    )
    assert time.monotonic() - started < 8
    result = result_of(outcome)
    assert result.outcome == "FAILED" and result.error is not None
    assert result.error.kind == "TIMEOUT" and result.effects == "UNKNOWN"
    assert result.process_terminated is True
    assert len(interrupts(rig)) == 1


async def test_process_dying_during_the_interrupt_grace_is_unresolved_effects(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "wait_interrupt"}, {"op": "hang"}], on_interrupt="exit")
    event = asyncio.Event()
    task = asyncio.create_task(rig.run(cancellation=event))
    await rig.wait_for_method("turn/start")
    event.set()
    result = result_of(await asyncio.wait_for(task, 10))
    assert result.outcome == "CANCELLED" and result.effects == "UNKNOWN"
    assert result.error is not None and result.error.kind == "CANCELLATION"


async def test_completed_turn_wins_over_a_late_timeout(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "complete", "status": "completed"}])
    result = result_of(await rig.run(request=make_request(timeout_seconds=1)))
    assert result.outcome == "SUCCEEDED" and not interrupts(rig)


async def test_provider_interrupt_without_a_request_is_a_provider_failure(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "complete", "status": "interrupted"}])
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.error is not None
    assert result.error.kind == "PROVIDER_FAILURE" and not interrupts(rig)


async def test_timeout_during_account_read_ends_before_any_turn(rig: Rig) -> None:
    rig.scenario(account_read="hang")
    result = result_of(await rig.run(request=make_request(timeout_seconds=1)))
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "TIMEOUT"
    assert result.process_terminated is True and "turn/start" not in rig.methods()


async def test_cancellation_during_thread_start_ends_before_any_turn(rig: Rig) -> None:
    rig.scenario(thread_start="hang")
    event = asyncio.Event()
    task = asyncio.create_task(rig.run(cancellation=event))
    await rig.wait_for_method("config/read")
    await asyncio.sleep(0.1)
    event.set()
    result = result_of(await asyncio.wait_for(task, 10))
    assert result.outcome == "CANCELLED" and result.effects == "NONE"
    assert result.provider_session_ref is None and "turn/start" not in rig.methods()


async def test_timeout_while_turn_start_is_unresolved_is_unknown(rig: Rig) -> None:
    rig.scenario(turn_start="hang")
    started = time.monotonic()
    outcome = await rig.run(
        adapter=rig.adapter(interrupt_grace_seconds=0.5), request=make_request(timeout_seconds=1)
    )
    assert time.monotonic() - started < 10
    result = result_of(outcome)
    assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
    assert result.finished_at is None and result.started_at is None
    assert result.error is not None and result.error.kind == "TIMEOUT"
    assert result.process_terminated is True and result.provider_session_ref == "thr-1"
    assert not interrupts(rig)  # no turn id is known


# ---- failures and process death ------------------------------------------------------------


@pytest.mark.parametrize("scenario", [{"account_read": "exit"}, {"thread_start": "exit"}])
async def test_process_death_before_turn_start_is_a_failure_with_no_effects(
    rig: Rig, scenario: dict[str, Any]
) -> None:
    rig.scenario(**scenario)
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.started_at is None and result.process_terminated is True
    assert "turn/start" not in rig.methods()


async def test_launch_failure_is_a_failure_with_no_effects(rig: Rig) -> None:
    rig.binary.write_text("#!/bin/sh\nexit 7\n")
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.process_terminated is True


async def test_rpc_error_on_thread_or_turn_start_is_a_provider_failure(rig: Rig) -> None:
    rig.scenario(thread_start="error")
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert "turn/start" not in rig.methods()

    rig.scenario(turn_start="error")
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.started_at is None and result.provider_session_ref == "thr-1"


@pytest.mark.parametrize(
    "scenario",
    [
        {"turn": [*agent_message("partial"), {"op": "exit", "code": 9}]},
        {"turn_start": "exit"},
    ],
)
async def test_process_death_after_turn_start_is_an_unknown_outcome(
    rig: Rig, scenario: dict[str, Any]
) -> None:
    rig.scenario(**scenario)
    result = result_of(await rig.run())
    assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
    assert result.finished_at is None
    assert result.error is not None and result.error.kind == "UNKNOWN_OUTCOME"
    assert result.provider_session_ref == "thr-1"
    assert result.process_terminated is True


async def test_stderr_and_environment_never_reach_the_result(rig: Rig) -> None:
    secret = "sk-super-secret-token-123"
    rig.scenario(turn=[{"op": "stderr", "text": secret}, {"op": "exit", "code": 1}])
    outcome = await rig.run()
    text = outcome.model_dump_json()
    assert secret not in text
    assert "/usr/bin:/bin" not in text and str(rig.profiles) not in text
    assert str(rig.workspace) not in text


# ---- error classification ------------------------------------------------------------------


def failed_turn(info: Any, *, rate_limit: bool = False, via_notification: bool = False) -> Any:
    steps: list[dict[str, Any]] = []
    if rate_limit:
        steps.append(
            {
                "op": "notify",
                "method": "account/rateLimits/updated",
                "params": {"rateLimits": {"rateLimitReachedType": "rate_limit_reached"}},
            }
        )
    error = {"message": "provider words that must not be copied", "codexErrorInfo": info}
    if via_notification:
        steps.append(
            {
                "op": "error",
                "params": {
                    "error": error,
                    "threadId": "thr-1",
                    "turnId": "turn-1",
                    "willRetry": False,
                },
            }
        )
        error = {"message": "failed"}
    steps.append({"op": "complete", "status": "failed", "error": error})
    return steps


@pytest.mark.parametrize(
    ("steps", "kind", "code"),
    [
        (failed_turn("usageLimitExceeded"), "VERIFIED_QUOTA", "usageLimitExceeded"),
        (
            failed_turn("usageLimitExceeded", via_notification=True),
            "VERIFIED_QUOTA",
            "usageLimitExceeded",
        ),
        (
            failed_turn("rateLimitExceeded", rate_limit=True),
            "VERIFIED_QUOTA",
            "codex.subscription_guard_stop",
        ),
        (failed_turn("rateLimitExceeded"), "PROVIDER_FAILURE", "rateLimitExceeded"),
        (failed_turn("serverOverloaded"), "PROVIDER_FAILURE", "serverOverloaded"),
        (failed_turn({"httpConnectionFailed": {}}), "PROVIDER_FAILURE", "codex.turn_failed"),
        (failed_turn(None), "PROVIDER_FAILURE", "codex.turn_failed"),
        (failed_turn("unauthorized"), "AUTHENTICATION", "unauthorized"),
        (failed_turn("unauthorized", via_notification=True), "AUTHENTICATION", "unauthorized"),
    ],
)
async def test_failed_turn_classification(
    rig: Rig, steps: list[dict[str, Any]], kind: str, code: str
) -> None:
    rig.scenario(turn=steps)
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.error is not None and result.error.kind == kind
    assert result.error.native_code == code
    assert "provider words" not in result.error.message
    if kind == "VERIFIED_QUOTA":
        assert result.quota is not None and result.quota.availability == "EXHAUSTED"
        assert result.quota.quota_evidence is not None
        assert result.quota.quota_evidence.source == "DECLARATION"
        assert result.quota.billing == "UNKNOWN" and result.quota.reset_at is None
    else:
        assert result.quota is None


async def test_retrying_error_notification_is_not_a_classification(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {
                "op": "error",
                "params": {
                    "error": {"message": "x", "codexErrorInfo": "usageLimitExceeded"},
                    "threadId": "thr-1",
                    "turnId": "turn-1",
                    "willRetry": True,
                },
            },
            {"op": "complete", "status": "failed", "error": {"message": "failed"}},
        ]
    )
    result = result_of(await rig.run())
    assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
    assert result.quota is None


async def test_failed_turn_with_effects_has_unknown_effects(rig: Rig) -> None:
    rig.scenario(
        turn=[
            {"op": "item", "phase": "completed", "item": command_item("completed")},
            {"op": "complete", "status": "failed", "error": {"message": "x"}},
        ]
    )
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.effects == "UNKNOWN"


# ---- caller cancellation and teardown ------------------------------------------------------


async def test_caller_task_cancellation_tears_everything_down(rig: Rig) -> None:
    ready = rig.tmp_path / "grandchild.ready"
    pidfile = rig.tmp_path / "grandchild.pid"
    rig.scenario(
        turn=[
            {
                "op": "spawn_grandchild",
                "readyFile": str(ready),
                "pidFile": str(pidfile),
                "ignoreTerm": True,
            },
            {"op": "hang"},
        ]
    )
    task = asyncio.create_task(rig.run(request=make_request(timeout_seconds=60)))
    deadline = time.monotonic() + 10
    while not pidfile.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert pidfile.exists()
    grandchild = int(pidfile.read_text())
    server = int(rig.pidfile.read_text())
    assert alive(grandchild) and alive(server)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await assert_gone(server, grandchild)


async def test_a_second_caller_cancellation_during_cleanup_still_completes_close(
    rig: Rig,
) -> None:
    rig.scenario(turn=[{"op": "hang"}])
    task = asyncio.create_task(rig.run(request=make_request(timeout_seconds=60)))
    await rig.wait_for_method("turn/start")
    await asyncio.sleep(0.1)
    server = int(rig.pidfile.read_text())
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await assert_gone(server)


async def test_caller_cancellation_during_setup_tears_down(rig: Rig) -> None:
    rig.scenario(thread_start="hang")
    task = asyncio.create_task(rig.run(request=make_request(timeout_seconds=60)))
    await rig.wait_for_method("config/read")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await assert_gone(int(rig.pidfile.read_text()))


async def test_caller_cancellation_while_waiting_for_an_authorizer(rig: Rig) -> None:
    rig.scenario(turn=approval_turn(COMMAND_APPROVAL, "declined"))
    entered = asyncio.Event()

    async def hang(intent: ActionIntent) -> ActionPolicyDecision:
        entered.set()
        await asyncio.sleep(60)
        raise AssertionError("unreachable")

    task = asyncio.create_task(
        rig.run(
            adapter=rig.adapter(approval_timeout_seconds=30),
            request=make_request(timeout_seconds=60),
            authorizer=hang,
        )
    )
    await asyncio.wait_for(entered.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await assert_gone(int(rig.pidfile.read_text()))


async def test_no_process_survives_a_normal_run(rig: Rig) -> None:
    rig.scenario(turn=[{"op": "complete", "status": "completed"}])
    result = result_of(await rig.run())
    assert result.process_terminated is True
    await assert_gone(int(rig.pidfile.read_text()))


# ---- result assembly -----------------------------------------------------------------------


def test_unconfirmed_teardown_downgrades_a_forced_outcome(rig: Rig) -> None:
    from agent_harness.providers.codex.adapter import _Session

    adapter = rig.adapter()
    request = make_request()
    session = _Session(request)
    session.thread_id = "thr-1"
    draft = _Outcome("FAILED", "TIMEOUT", "request timeout elapsed", None, "UNKNOWN", forced=True)
    unit = "agent-harness-profile.fixture-attempt.fixture.scope"
    session.unit_full = unit
    gone = adapter._finish(session, draft, TerminationReport(1, True, True, True, unit))
    assert result_of(gone).outcome == "FAILED" and result_of(gone).process_terminated is True
    # A process-group observation without the scope unit (or of another unit) is no proof.
    for foreign in (None, "agent-harness-other-attempt.scope"):
        unscoped = adapter._finish(session, draft, TerminationReport(1, True, True, True, foreign))
        assert result_of(unscoped).outcome == "UNKNOWN"
        assert result_of(unscoped).process_terminated is None
    survived = adapter._finish(session, draft, TerminationReport(None, True, True, False, unit))
    result = result_of(survived)
    assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
    assert result.finished_at is None and result.process_terminated is None
    assert result.error is not None and result.error.kind == "TIMEOUT"
    unseen = adapter._finish(session, draft, None)
    assert result_of(unseen).outcome == "UNKNOWN" and result_of(unseen).process_terminated is None


def test_unknown_outcome_drafts_always_carry_unknown_effects() -> None:
    assert _Outcome("UNKNOWN").effects == "UNKNOWN"
    assert _Outcome("UNKNOWN", effects="NONE").effects == "UNKNOWN"
    assert _Outcome("FAILED").effects == "NONE"


def test_provider_session_ref_contract() -> None:
    base: dict[str, Any] = {
        "request_id": "request.fixture",
        "scope": SCOPE,
        "attempt_id": "attempt.fixture",
        "outcome": "UNKNOWN",
        "observed_at": NOW,
        "effects": "UNKNOWN",
    }
    assert ProviderExecutionResult.model_validate(base).provider_session_ref is None
    assert (
        ProviderExecutionResult.model_validate(
            {**base, "provider_session_ref": "0192-thread"}
        ).provider_session_ref
        == "0192-thread"
    )
    for bad in ("", "x" * 513, 7):
        with pytest.raises(ValidationError):
            ProviderExecutionResult.model_validate({**base, "provider_session_ref": bad})


# ---- durable digest stability of the additive field ------------------------------------------

# Produced by develop 7c6b729 (before provider_session_ref existed) from build_pinned_receipt().
PINNED_RECEIPT_DIGEST = "0730e219dbfcda19febc8f8f276637af06204a08dd4d77fcdcb523c0be2ddd94"
PINNED_RESULT_JSON = (
    '{"schema_version":1,"request_id":"request.pin","scope":{"schema_version":1,'
    '"project_id":"project.pin","task_id":"task.pin","run_id":"run.pin"},'
    '"attempt_id":"attempt.pin","outcome":"UNKNOWN","started_at":null,"finished_at":null,'
    '"observed_at":"2026-11-03T12:00:00Z","process_terminated":null,"effects":"UNKNOWN",'
    '"artifacts":[],"error":{"schema_version":1,"kind":"UNKNOWN_OUTCOME","message":"pinned",'
    '"observed_at":"2026-11-03T12:00:00Z","native_code":null},"quota":null}'
)


def test_receipt_digest_and_json_without_a_session_ref_match_pre_change_develop() -> None:
    receipt = build_pinned_receipt()
    result = receipt.response.exchange.result
    assert result is not None and result.provider_session_ref is None
    assert receipt.fingerprint == PINNED_RECEIPT_DIGEST
    assert result.model_dump_json() == PINNED_RESULT_JSON
    assert "provider_session_ref" not in result.model_dump(mode="json")
    assert "provider_session_ref" not in result.model_dump()


def test_session_ref_round_trips_and_changes_the_digest() -> None:
    receipt = build_pinned_receipt()
    result = receipt.response.exchange.result
    assert result is not None
    with_ref = result.model_copy(update={"provider_session_ref": "thr-1"})
    assert with_ref.model_dump(mode="json")["provider_session_ref"] == "thr-1"
    assert ProviderExecutionResult.model_validate_json(with_ref.model_dump_json()) == with_ref
    assert ProviderExecutionResult.model_validate(with_ref.model_dump()) == with_ref
    batch = receipt.response.exchange.model_copy(update={"result": with_ref})
    changed = receipt.model_copy(
        update={"response": receipt.response.model_copy(update={"exchange": batch})}
    )
    assert changed.fingerprint != PINNED_RECEIPT_DIGEST
    # Reading back a retained response that never had the field still validates.
    assert (
        ProviderExecutionResult.model_validate_json(PINNED_RESULT_JSON).provider_session_ref is None
    )


# ---- profile lock and scope (M2-03b wiring) -------------------------------------------------

UNIT = f"agent-harness-{FIXTURE_PROFILE}-attempt.fixture.scope"
PROFILE_DIR = "profile.fixture"
CRASH_RUNNER = Path(__file__).resolve().parents[1] / "codex_adapter_runner_process.py"
SUCCESS_TURN = [{"op": "complete", "status": "completed"}]


def config_file(rig: Rig) -> Path:
    return rig.profiles / PROFILE_DIR / "codex" / "config.toml"


def assert_lock_free(rig: Rig) -> None:
    lock = try_lock_profile(rig.profiles, FIXTURE_PROFILE)
    assert lock is not None, "the profile lock is still held"
    lock.release()


def start_leftover(unit: str) -> subprocess.Popen[bytes]:
    runtime = f"/run/user/{os.getuid()}"
    return subprocess.Popen(
        ["/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect"]
        + [f"--unit={unit}", "--", "/usr/bin/sleep", "120"],
        env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": runtime},
        start_new_session=True,
    )


async def wait_unit_loaded(unit: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not unit_loaded(unit) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert unit_loaded(unit)


async def test_execution_runs_in_the_attempt_named_scope_under_the_lock(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs: list[LaunchSpec] = []

    class Recording(AppServerClient[TerminationReport]):
        def __init__(self, spec: LaunchSpec, **kwargs: Any) -> None:
            specs.append(spec)
            super().__init__(spec, **kwargs)

    monkeypatch.setattr(adapter_module, "AppServerClient", Recording)
    rig.scenario(turn=[{"op": "sleep", "seconds": 1.0}, *SUCCESS_TURN])
    adapter = rig.adapter()
    task = asyncio.ensure_future(adapter.execute(make_request(), make_snapshot(), make_attempt()))
    await rig.wait_for_method("turn/start")
    # Mid-turn the profile is busy for everyone else, and the unit carries the Attempt id.
    assert try_lock_profile(rig.profiles, FIXTURE_PROFILE) is None
    assert unit_loaded(UNIT)
    outcome = await task
    assert len(specs) == 1 and specs[0].scope is not None
    assert specs[0].scope.unit_full == UNIT
    assert specs[0].scope.lock.profile_id == FIXTURE_PROFILE
    result = result_of(outcome)
    assert result.outcome == "SUCCEEDED" and result.process_terminated is True
    # Settled: the scope is gone and its cgroup empty, then the lock was released.
    assert await scope_cgroup_empty(ScopeSettings(), UNIT) is True
    assert not unit_loaded(UNIT)
    assert_lock_free(rig)


async def test_busy_profile_is_a_non_provider_failure_without_process_or_config(
    rig: Rig,
) -> None:
    holder = try_lock_profile(rig.profiles, FIXTURE_PROFILE)
    assert holder is not None
    rig.scenario(turn=SUCCESS_TURN)
    try:
        with pytest.raises(CodexProfileBusyError) as info:
            await rig.run()
    finally:
        holder.release()
    error = info.value
    assert isinstance(error, CodexNonProviderError)
    assert error.code == "PROFILE_BUSY" and error.profile_id == FIXTURE_PROFILE
    assert isinstance(error.holder, ProfileHolder)
    assert not rig.pidfile.exists() and rig.received() == []  # no process was started
    assert not config_file(rig).exists()  # nothing was regenerated
    assert await list_profile_units(ScopeSettings(), FIXTURE_PROFILE) == ()
    result = result_of(await rig.run())  # free again
    assert result.outcome == "SUCCEEDED"


async def test_unavailable_boundary_is_a_non_provider_failure(rig: Rig, tmp_path: Path) -> None:
    scope = ScopeSettings(runtime_dir=tmp_path / "no-runtime-dir")
    adapter = rig.adapter(scope=scope)
    with pytest.raises(CodexLaunchBoundaryError) as info:
        await rig.run(adapter=adapter)
    assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    assert info.value.contained is True and isinstance(info.value, CodexNonProviderError)
    assert not rig.pidfile.exists() and rig.received() == []
    assert not config_file(rig).exists()
    assert_lock_free(rig)


async def test_scope_creation_failure_is_a_boundary_failure_not_a_provider_failure(
    rig: Rig, tmp_path: Path
) -> None:
    launcher = tmp_path / "systemd-run"
    launcher.write_text("#!/bin/sh\nexit 1\n")
    launcher.chmod(0o755)
    adapter = rig.adapter(scope=ScopeSettings(systemd_run=launcher, join_timeout=5.0))
    with pytest.raises(CodexLaunchBoundaryError) as info:
        await rig.run(adapter=adapter)
    assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    assert not rig.pidfile.exists() and rig.received() == []  # the provider never ran
    assert not unit_loaded(UNIT)
    assert_lock_free(rig)


async def test_leftover_units_are_cleared_after_the_lock_and_before_the_run(
    rig: Rig,
) -> None:
    other = "agent-harness-profile.fixture-b-x1"  # a different profile (id "profile.fixture-b")
    leftover_unit = f"agent-harness-{FIXTURE_PROFILE}-old1"
    procs = [start_leftover(leftover_unit), start_leftover(other)]
    try:
        await wait_unit_loaded(f"{leftover_unit}.scope")
        await wait_unit_loaded(f"{other}.scope")
        rig.scenario(turn=SUCCESS_TURN)
        result = result_of(await rig.run())
        assert result.outcome == "SUCCEEDED" and result.process_terminated is True
        assert not unit_loaded(f"{leftover_unit}.scope")  # the profile's leftover was stopped
        assert unit_loaded(f"{other}.scope")  # another profile's unit was not touched
    finally:
        for unit in (f"{other}.scope", f"{leftover_unit}.scope"):
            subprocess.run(
                ["/usr/bin/systemctl", "--user", "stop", unit],
                env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
                capture_output=True,
                check=False,
                timeout=30,
            )
        for proc in procs:
            proc.kill()
            proc.wait()


async def test_unprovable_leftover_is_a_non_provider_failure_and_frees_the_lock(
    rig: Rig, tmp_path: Path
) -> None:
    from test_codex_scope_launch import FakeSystemctl

    prepare_lock = try_lock_profile(rig.profiles, FIXTURE_PROFILE)  # creates the lock file
    assert prepare_lock is not None
    prepare_lock.release()
    fake = FakeSystemctl(tmp_path / "fs", rig.profiles / PROFILE_DIR / "profile.lock")
    fake.state["effective"] = False  # neither stop nor kill empties the cgroup
    fake.save()
    stuck = f"agent-harness-{FIXTURE_PROFILE}-stuck.scope"
    fake.add_unit(stuck, populated=True)
    adapter = rig.adapter(scope=fake.settings())
    with pytest.raises(CodexLeftoverUnitError) as info:
        await rig.run(adapter=adapter)
    assert info.value.code == "LEFTOVER_UNIT_NOT_EMPTY" and info.value.units == (stuck,)
    assert isinstance(info.value, CodexNonProviderError)
    assert not rig.pidfile.exists() and rig.received() == []
    assert not config_file(rig).exists()
    assert_lock_free(rig)


async def test_unproven_scope_teardown_never_claims_process_terminated(
    rig: Rig, tmp_path: Path
) -> None:
    from test_codex_scope_launch import FakeSystemctl

    prepare_lock = try_lock_profile(rig.profiles, FIXTURE_PROFILE)
    assert prepare_lock is not None
    # Real systemd-run, but a systemctl that never shows the scope empty: teardown cannot
    # observe "scope cgroup empty", so the receipt must not claim it.
    fake = FakeSystemctl(tmp_path / "fs", prepare_lock.path)
    prepare_lock.release()
    fake.state["effective"] = False
    fake.state["first_show_not_found"] = True  # the pre-launch name check sees no unit
    fake.save()
    fake.add_unit(UNIT, populated=True, listed=False)
    rig.scenario(turn=SUCCESS_TURN)
    result = result_of(await rig.run(adapter=rig.adapter(scope=fake.settings())))
    assert result.outcome == "SUCCEEDED"  # the turn itself was confirmed finished
    assert result.process_terminated is None
    assert_lock_free(rig)  # released after teardown; the unit's descriptor is gone with it


async def test_crashed_runner_leaves_the_lock_held_by_the_scoped_child(
    rig: Rig, tmp_path: Path
) -> None:
    # The scoped codex shim leaves a background process in the scope, so the scope outlives
    # the app-server (which exits when the runner dies) and keeps the inherited lock.
    shim = tmp_path / "codex-crash"
    shim.write_text(f'#!/bin/sh\nsleep 300 >/dev/null 2>&1 &\nexec "{rig.binary}" "$@"\n')
    shim.chmod(0o755)
    rig.scenario(turn=[{"op": "hang"}])
    runner = subprocess.Popen(
        [sys.executable, str(CRASH_RUNNER), str(rig.profiles), str(shim), str(rig.workspace)],
        start_new_session=True,
    )
    try:
        await rig.wait_for_method("turn/start", timeout=30.0)
        runner.send_signal(signal.SIGKILL)
        runner.wait(timeout=10)
        await asyncio.sleep(0.5)
        assert unit_loaded(UNIT)  # the scope survived its runner
        with pytest.raises(CodexProfileBusyError) as info:
            await rig.run()
        assert info.value.holder.units == (UNIT,)
        assert try_lock_profile(rig.profiles, FIXTURE_PROFILE) is None
        # Stopping the scope proves the cgroup empty; only then is the profile free again.
        assert await stop_unit_and_prove_empty(ScopeSettings(), UNIT) is True
        rig.scenario(turn=SUCCESS_TURN)
        result = result_of(await rig.run())
        assert result.outcome == "SUCCEEDED" and result.process_terminated is True
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()


async def test_caller_cancellation_empties_the_scope_before_the_lock_is_released(
    rig: Rig,
) -> None:
    rig.scenario(turn=[{"op": "hang"}])
    task = asyncio.ensure_future(
        rig.adapter().execute(make_request(), make_snapshot(), make_attempt())
    )
    await rig.wait_for_method("turn/start")
    assert unit_loaded(UNIT)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not unit_loaded(UNIT)
    assert await scope_cgroup_empty(ScopeSettings(), UNIT) is True
    assert_lock_free(rig)


async def test_boundary_error_subclass_of_app_server_error_is_not_a_provider_failure(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.providers.codex.client import LaunchBoundaryError
    from agent_harness.providers.codex.launch import LaunchBoundaryUnavailableError

    async def refuse(self: AppServerClient[TerminationReport]) -> Any:
        raise LaunchBoundaryError(LaunchBoundaryUnavailableError("x", contained=False))

    monkeypatch.setattr(AppServerClient, "start", refuse)
    with pytest.raises(CodexLaunchBoundaryError) as info:
        await rig.run()
    assert info.value.contained is False
    assert_lock_free(rig)  # released even though the launcher was not proven gone


async def test_other_app_server_errors_are_still_provider_failures(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.providers.codex.client import TransportError

    async def refuse(self: AppServerClient[TerminationReport]) -> Any:
        raise TransportError("x")

    monkeypatch.setattr(AppServerClient, "start", refuse)
    result = result_of(await rig.run())
    assert result.outcome == "FAILED" and result.error is not None
    assert result.error.kind == "PROVIDER_FAILURE"
    assert result.error.native_code == "codex.app_server_failure"


# ---- credential eligibility gate ---------------------------------------------------------------


@pytest.mark.parametrize("case", GATE_CASES)
async def test_ineligible_credential_refuses_before_any_process_and_is_not_a_provider_failure(
    rig: Rig, case: str
) -> None:
    rig.scenario()
    break_eligibility(rig.profiles, "profile.fixture", case)
    with pytest.raises(CodexCredentialNotEligibleError) as info:
        await rig.run()
    error = info.value
    assert isinstance(error, CodexNonProviderError)
    assert error.reason == GATE_REASONS[case]
    assert error.code == "CREDENTIAL_NOT_ELIGIBLE"
    assert error.contained is True and error.process_started is False
    assert str(error) == "Codex credential is not eligible"
    assert str(rig.profiles) not in repr(vars(error))
    assert not rig.pidfile.exists() and not rig.log.exists()


async def test_changed_auth_file_quarantines_the_profile_and_stays_refused(rig: Rig) -> None:
    rig.scenario()
    break_eligibility(rig.profiles, "profile.fixture", "CHANGED")
    for expected in ("AUTH_FILE_CHANGED", "STATE_QUARANTINED"):
        with pytest.raises(CodexCredentialNotEligibleError) as info:
            await rig.run()
        assert info.value.reason == expected
    assert not rig.pidfile.exists() and not rig.log.exists()


async def test_launch_identity_change_after_eligibility_check_refuses_before_spawn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.scenario()

    def require_then_replace_auth(*args: Any, **kwargs: Any) -> Any:
        grant = require_eligible_credential(*args, **kwargs)
        auth_file = prepare_profile_home(rig.profiles, "profile.fixture").codex_home / "auth.json"
        auth_file.write_text("offline replacement marker", encoding="ascii")
        auth_file.chmod(0o600)
        return grant

    monkeypatch.setattr(
        "agent_harness.providers.codex.adapter.require_eligible_credential",
        require_then_replace_auth,
    )
    with pytest.raises(CodexCredentialNotEligibleError):
        await rig.run()
    assert not rig.pidfile.exists() and not rig.log.exists()


async def test_credential_refusal_releases_the_profile_lock(rig: Rig) -> None:
    rig.scenario()
    break_eligibility(rig.profiles, "profile.fixture", "PRESENT_UNVERIFIED")
    with pytest.raises(CodexCredentialNotEligibleError):
        await rig.run()
    lock = try_lock_profile(rig.profiles, "profile.fixture")
    assert lock is not None
    lock.release()
