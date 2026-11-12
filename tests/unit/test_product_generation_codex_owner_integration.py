from __future__ import annotations

import asyncio
import hashlib
import multiprocessing
import os
import signal
import sys
import time
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from codex_credential_support import seed_eligible
from test_codex_process_use import _manager_root_identity, _observation_v2
from test_codex_process_use_recovery import _manager_snapshot
from test_product_runtime_resource_factory import (
    PROJECTS,
    _process_bound_generation_inputs,
    _valid_root,
)

from agent_harness.contracts import GlobalInstructionBundle
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    AdapterContext,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    QuotaReading,
    RunnerBusy,
)
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.providers.codex.client import (
    AppServerStreams,
    ExternalAppServerJoinReceipt,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.providers.codex.process_supervisor import LifecycleResult, Resolution
from agent_harness.providers.codex.process_use import (
    TaskAttemptProcessUseIntentV2,
    build_process_use_intent_v2,
    encode_observed_process_use_v2,
)
from agent_harness.runtime.product_generation import (
    ProductRuntimeGeneration,
    _ProductRuntimeTestComposition,
)
from agent_harness.runtime.product_owner_operation import (
    OwnerOperationLaunchEvidence,
    OwnerScopeSupervisor,
)
from agent_harness.runtime.product_process_use_requests import (
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state.invocations import ProviderProcessUseEventInput

FAKE_SERVER = Path(__file__).resolve().parents[1] / "codex_fake_app_server.py"
FIXTURE_ROLE = "role.codex.generation-test"


def test_generation_codex_adapter_uses_owner_coordinator_with_fake_app_server(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path, role_id=FIXTURE_ROLE)
    pid_file = tmp_path / "fake-app-server.pid"
    log_file = tmp_path / "fake-app-server.log"
    scenario_file = tmp_path / "fake-app-server.json"
    wrapper = tmp_path / "fake-codex"
    scenario_file.write_text(
        '{"effective":{"sandbox":{"type":"workspaceWrite",'
        '"networkAccess":false,"excludeSlashTmp":true,'
        '"excludeTmpdirEnvVar":true}},"turn":[{"op":"item",'
        '"phase":"completed","item":{"type":"agentMessage",'
        '"id":"message-1","text":"Fake turn completed."}},'
        '{"op":"complete","status":"completed"}]}',
        encoding="ascii",
    )
    wrapper.write_text(
        "#!/bin/sh\n"
        f'echo $$ > "{pid_file}"\n'
        f'exec "{sys.executable}" -I "{FAKE_SERVER}" --log "{log_file}" '
        f'--scenario "{scenario_file}" "$@"\n',
        encoding="ascii",
    )
    wrapper.chmod(0o700)

    context = multiprocessing.get_context("fork")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(
        target=_generation_codex_task_child,
        args=(str(root), str(wrapper), child),
        name="generation-codex-owner-integration",
    )
    process.start()
    child.close()
    try:
        assert parent.poll(15), "generation Codex Task visit did not report evidence"
        result = parent.recv()
        assert result[0] == "ok", result
        assert result[1:] == ("CodexAppServerAdapter", "FINISH", "unresolved", 1)
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
        _stop_fake_server(pid_file)
    assert not process.is_alive()
    assert process.exitcode == -signal.SIGTERM
    log = log_file.read_text(encoding="ascii")
    assert '"method":"initialize"' in log
    assert '"method":"thread/start"' in log
    assert '"method":"turn/start"' in log


def _generation_codex_task_child(root: str, codex_binary: str, connection: Any) -> None:
    try:
        asyncio.run(_exercise_generation_codex_task(Path(root), Path(codex_binary), connection))
    except BaseException as error:
        connection.send(("error", type(error).__name__, traceback.format_exc()))
        connection.close()
        os._exit(1)


async def _exercise_generation_codex_task(root: Path, codex_binary: Path, connection: Any) -> None:
    resources, owner_lock, identity, pins, boundary_context = _process_bound_generation_inputs(
        root,
        role_id=FIXTURE_ROLE,
        codex_binary=str(codex_binary),
        client_limits={
            "default_call_timeout": 2,
            "handshake_timeout": 2,
            "server_request_timeout": 2,
            "close_grace": 0.2,
            "term_wait": 0.5,
            "kill_wait": 1,
            "exit_drain": 0.1,
        },
    )
    project_id, profile_id = pins.entries[0][:2]
    assert project_id in PROJECTS
    seed_eligible(Path(pins.resolve(project_id, profile_id).capsule.profiles_root.path), profile_id)
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.generation-codex",
            revision=1,
            text="Exercise only the repository fake AppServer.",
        ),
        snapshot_id="snapshot.generation-codex",
        created_at=datetime.now(UTC),
    )

    process: asyncio.subprocess.Process | None = None
    streams: AppServerStreams | None = None
    launch_requests: list[TaskProcessUseLaunchRequest] = []
    launch_locks: list[ProfileLock] = []
    resolution_requests: list[ProcessUseResolutionRequest] = []
    resolution_receipts: list[ExternalAppServerJoinReceipt] = []
    boundary_requests: list[ProcessBoundaryRequest] = []

    class UnresolvedSupervisor:
        async def finish(self, *_args: Any, **_kwargs: Any) -> LifecycleResult:
            return LifecycleResult(
                Resolution.UNRESOLVED,
                reason="accepted exact-unit cleanup and fresh emptiness evidence are unavailable",
            )

        async def abort(self, *_args: Any, **_kwargs: Any) -> LifecycleResult:
            return await self.finish()

    async def launch_handler(
        request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
        lock: ProfileLock,
    ) -> OwnerOperationLaunchEvidence:
        assert isinstance(request, TaskProcessUseLaunchRequest)
        nonlocal process, streams
        launch_requests.append(request)
        launch_locks.append(lock)
        process = await asyncio.create_subprocess_exec(
            *request.argv,
            cwd=request.cwd,
            env=dict(cast(Mapping[str, str], request.environment)),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert (
            process.stdin is not None and process.stdout is not None and process.stderr is not None
        )
        streams = AppServerStreams.from_asyncio_streams(
            process.stdin, process.stdout, process.stderr
        )
        selected = pins.resolve(request.invocation_key.scope.project_id, request.profile_id)
        recorded_at = datetime.now(UTC)
        manager_root = (
            f"/user.slice/user-{selected.capsule.runtime_uid}.slice/"
            f"user@{selected.capsule.runtime_uid}.service"
        )
        typed_intent, parent_intent = build_process_use_intent_v2(
            selected.capsule,
            request.profile_id,
            manager_root,
            _manager_root_identity(selected.capsule, manager_root),
            invocation_key=request.invocation_key,
            intent_at=recorded_at,
        )
        assert type(typed_intent) is TaskAttemptProcessUseIntentV2
        resources.invocations.create_process_use_intent(parent_intent)
        observed = _observation_v2(typed_intent, selected.capsule)
        observed_event = resources.invocations.append_process_use_event(
            ProviderProcessUseEventInput(
                process_use_id=parent_intent.process_use_id,
                sequence=1,
                event_kind="OBSERVED",
                event_payload=encode_observed_process_use_v2(
                    observed, parent_intent, typed_intent, selected.capsule
                ),
                recorded_at=recorded_at,
            )
        )
        record = resources.invocations.get_process_use(parent_intent.process_use_id)
        assert record is not None
        placement = ProcessUseLaunchPlacement(
            request.request_id, "result.generation-codex", streams
        )
        return OwnerOperationLaunchEvidence(
            placement=placement,
            supervisor=cast(OwnerScopeSupervisor, UnresolvedSupervisor()),
            supervisor_request_id=placement.request_id,
            supervisor_result_id=placement.result_id,
            typed_intent=typed_intent,
            process_use_record=record,
            observed=observed,
            observed_event=observed_event,
            manager_anchor_identity=_manager_snapshot(typed_intent, selected.capsule, recorded_at),
        )

    async def resolution_handler(
        request: ProcessUseResolutionRequest,
        receipt: ExternalAppServerJoinReceipt,
    ) -> ProcessUseTerminalReply:
        assert streams is not None
        assert external_session_join_receipt_matches(streams, receipt)
        resolution_requests.append(request)
        resolution_receipts.append(receipt)
        assert process is not None
        if process.returncode is None:
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except TimeoutError:
            process.kill()
            await process.wait()
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    async def fake_boundary(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
        boundary_requests.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="process.use.generation-codex",
            unit_name="codex-profile-generation-codex.scope",
            empty=True,
        )

    composition = _ProductRuntimeTestComposition(
        pins=pins,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
        process_boundary_v2=fake_boundary,
        process_boundary_context=boundary_context,
    )
    generation = ProductRuntimeGeneration(
        resources, owner_lock, identity, _test_composition=composition
    )
    runner = cast(
        ProductRunner,
        next(binding.runner for binding in generation.bindings if binding.project_id == project_id),
    )
    coordinator = generation._owner_operation_coordinator
    assert coordinator is not None
    assert coordinator._pins is pins

    async def available_quota(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> QuotaReading:
        assert owner_process_use_port is not None
        assert owner_process_use_observation_id.startswith("quota.observation.")
        return _available_reading()

    runner._observer = cast(Any, available_quota)
    adapter_instances: list[Any] = []
    original_factory = runner._adapter_factory

    def record_real_adapter(context: AdapterContext) -> Any:
        adapter = original_factory(context)
        from agent_harness.providers.codex.adapter import CodexAppServerAdapter

        assert type(adapter) is CodexAppServerAdapter
        assert cast(Any, context.owner_process_use_port) is coordinator.port
        adapter_instances.append(adapter)
        return adapter

    runner._adapter_factory = record_real_adapter
    key = await runner.submit(
        task_id="task.generation-codex",
        goal="Complete the fake AppServer fixture turn.",
        acceptance_criteria=("The fake AppServer turn completes.",),
        snapshot_id="snapshot.generation-codex",
    )
    visit = asyncio.create_task(runner.run(key), name="generation-codex-task-visit")
    try:
        for _ in range(1000):
            binding = coordinator._active_binding
            if binding is not None and binding.unresolved:
                break
            await asyncio.sleep(0.01)
        binding = coordinator._active_binding
        assert binding is not None and binding.unresolved
        assert len(adapter_instances) == 1
        assert len(launch_requests) == len(launch_locks) == len(resolution_requests) == 1
        request = binding.launch_request
        assert isinstance(request, TaskProcessUseLaunchRequest)
        assert binding.task_key == key
        assert binding.pins == pins.resolve(project_id, profile_id)
        assert binding.resolution_request == resolution_requests[0]
        assert resolution_requests[0].request_id == request.request_id
        assert resolution_requests[0].result_id == "result.generation-codex"
        assert resolution_requests[0].resolution == "FINISH"
        assert resolution_receipts and binding.session_join is resolution_receipts[0]
        assert binding.terminal_reply is None
        assert binding.profile_lock is launch_locks[0] and binding.profile_lock.held
        assert generation.process_use_gate._active_lease is binding.lease
        assert binding.lease._owner_task is visit
        selected = pins.resolve(project_id, profile_id)
        assert request.runtime_id == identity.runtime_id
        assert request.generation_id == str(identity.generation)
        assert request.capsule_digest == pins.resolve(project_id, profile_id).capsule_digest
        assert request.provider_id == "provider.codex"
        assert request.profile_id == profile_id
        assert request.argv[0] == str(codex_binary)
        assert request.attempt_id == request.invocation_key.attempt_id
        assert request.cwd == selected.capsule.profiles[0].home.path
        assert request.profile_lock.profile_id == profile_id
        assert request.profile_lock.inode == selected.capsule.profiles[0].lock.inode
        invocation = resources.invocations.get_invocation_for_attempt(
            request.invocation_key.scope, request.attempt_id
        )
        assert invocation is not None
        assert invocation.plan.request.scope == request.invocation_key.scope
        assert invocation.plan.request.request_id == request.invocation_key.request_id
        assert invocation.plan.request.attempt_id == request.attempt_id
        assert invocation.phase == "DISPATCHED" and invocation.receipt is None
        assert hashlib.sha256(invocation.plan.model_dump_json().encode("ascii")).hexdigest() == (
            request.plan_digest
        )
        assert not visit.done()
        assert boundary_requests == []
        with pytest.raises(RunnerBusy):
            await runner.run(key)

        connection.send(
            ("ok", "CodexAppServerAdapter", "FINISH", "unresolved", len(launch_requests))
        )
        await asyncio.Event().wait()
    finally:
        if not visit.done():
            visit.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(visit, return_exceptions=True), timeout=3)
            except TimeoutError:
                os._exit(2)
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except TimeoutError:
                process.kill()
                await process.wait()
        if launch_locks and launch_locks[0].held:
            launch_locks[0].release()
        owner_lock.close()


def _available_reading() -> QuotaReading:
    from product_runner_support import reading

    return reading("AVAILABLE")


def _stop_fake_server(pid_file: Path) -> None:
    if not pid_file.exists():
        return
    try:
        process_id = int(pid_file.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return
    try:
        os.kill(process_id, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(process_id, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)
    try:
        os.kill(process_id, signal.SIGKILL)
    except ProcessLookupError:
        pass
