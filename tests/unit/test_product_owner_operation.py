"""Offline ProductRunner owner-operation integration checks."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import multiprocessing
import stat
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from codex_credential_support import seed_eligible, seed_present_unverified
from product_runner_support import PROJECT, RunnerEnv, make_env, reading, submit
from test_codex_process_use import (
    NOW,
    _manager_root_identity,
    _process_use_record,
    _stored_process_use_event,
)
from test_codex_process_use_recovery import _manager_snapshot
from test_codex_recovery_capsule import _make_v2_capsule

import agent_harness.runtime.product_owner_operation as owner_operation_module
from agent_harness.contracts import ProviderExecutionRequest, RunScope
from agent_harness.contracts.execution import AttemptRecord
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.product_runner_types import ProductRunnerSettings, RunnerBusy, RunnerRefused
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    ClientLimits,
    ExternalAppServerClient,
    OutgoingVerdict,
)
from agent_harness.providers.codex.launch import (
    ProfileBusy,
    ProfileLock,
    ScopeSettings,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.process_use import (
    CodexObservedProcessUseV2,
    build_process_use_intent_v2,
    encode_observed_process_use_v2,
    expected_unit_description,
)
from agent_harness.providers.codex.recovery_capsule import (
    ProfilePaths,
    RecoveryCapsuleV2,
    capsule_sha256,
    capture_recovery_capsule_v2,
)
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.local import read_current_process_identity
from agent_harness.runtime.product_owner_operation import (
    OwnerOperationLaunchEvidence,
    ProductOwnerOperationCoordinator,
    ProductOwnerOperationError,
    ProductOwnerOperationPins,
    ProductOwnerOperationPinSet,
    QuotaOwnerOperation,
    TaskOwnerOperation,
    _OwnerOperationBinding,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_process_use_pump import (
    LaunchRequest,
    ProductProcessUsePumpError,
    ProductProcessUsePumpUnresolved,
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestRejected,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state import ProviderInvocationPlan, TaskKey
from agent_harness.state.invocations import ProviderInvocationKey, ProviderProcessUseEventInput


class _Supervisor:
    async def finish(self, _request: object, *, session_join: object = None) -> object:
        return None

    async def abort(self, _request: object, *, session_join: object = None) -> object:
        return None

    async def wait_for_process_exit(self) -> bool:
        return False

    async def close_output_endpoints_after_proven_empty(self, _ticket: object) -> bool:
        return True

    def release_after_proven_empty(self, _ticket: object) -> None:
        return None


def _capsule(
    tmp_path: Path, *, include_second_profile: bool = False, eligible: bool = True
) -> RecoveryCapsuleV2:
    capsule = _build_capsule(tmp_path, include_second_profile=include_second_profile)
    if eligible:
        # The owner spawn path rechecks credential eligibility under the profile lock.
        for item in capsule.profiles:
            seed_eligible(Path(capsule.profiles_root.path), item.profile_id)
    return capsule


def _build_capsule(tmp_path: Path, *, include_second_profile: bool) -> RecoveryCapsuleV2:
    original = _make_v2_capsule(tmp_path)
    profile_root = Path(original.profiles_root.path) / "profile.alpha"
    profile_root.mkdir(mode=0o700)
    codex_home = profile_root / "codex"
    codex_home.mkdir(mode=0o700)
    home = profile_root / "home"
    home.mkdir(mode=0o700)
    lock = profile_root / "profile.lock"
    lock.touch(mode=0o600)
    profiles = [ProfilePaths("profile.alpha", profile_root, codex_home, home, lock)]
    memberships = [(PROJECT, "profile.alpha")]
    if include_second_profile:
        second_root = Path(original.profiles_root.path) / "profile.beta"
        second_root.mkdir(mode=0o700)
        second_codex = second_root / "codex"
        second_codex.mkdir(mode=0o700)
        second_home = second_root / "home"
        second_home.mkdir(mode=0o700)
        second_lock = second_root / "profile.lock"
        second_lock.touch(mode=0o600)
        profiles.append(
            ProfilePaths("profile.beta", second_root, second_codex, second_home, second_lock)
        )
        memberships.append(("project.second", "profile.beta"))
    executables = {item.name: Path(item.identity.physical.path) for item in original.executables}
    return capture_recovery_capsule_v2(
        runtime_id=original.runtime_id,
        candidate_generation=original.candidate_generation,
        adapter_identity=original.adapter_identity,
        cli_identity=original.cli_identity,
        codex_executable=executables["codex"],
        busctl_executable=executables["busctl"],
        profiles_root=Path(original.profiles_root.path),
        profiles=tuple(profiles),
        project_profiles=tuple(memberships),
        runtime_uid=original.runtime_uid,
        runtime_username=original.runtime_username,
        scope=ScopeSettings(
            systemd_run=executables["systemd_run"],
            systemctl=executables["systemctl"],
            env_binary=executables["env"],
            launcher_path=original.scope.launcher_path,
            runtime_dir=Path(original.scope.runtime_dir),
            cgroup_root=Path(original.scope.cgroup_root),
            command_timeout=original.scope.command_timeout,
            stop_timeout=original.scope.stop_timeout,
            kill_wait=original.scope.kill_wait,
            join_timeout=original.scope.join_timeout,
            poll_interval=original.scope.poll_interval,
        ),
        client=ClientLimits(**original.client.model_dump()),
        provider_runtime_digest=original.provider_runtime_digest,
        profile_scope_inventory_protocol=original.profile_scope_inventory_protocol,
    )


def _pins(
    capsule: RecoveryCapsuleV2, *, profile_id: str = "profile.alpha"
) -> ProductOwnerOperationPins:
    typed, _parent = _typed_intent(
        capsule,
        profile_id=profile_id,
        invocation_key=ProviderInvocationKey(
            scope=RunScope(
                project_id=PROJECT if profile_id == "profile.alpha" else "project.second",
                task_id="task.one",
                run_id="run.one",
            ),
            attempt_id="attempt.one",
            request_id="request.one",
        ),
    )
    return ProductOwnerOperationPins(
        owner_identity=RuntimeOwnerIdentity(
            runtime_id=capsule.runtime_id,
            generation=capsule.candidate_generation,
            owner_token="a" * 64,
        ),
        owner_process=read_current_process_identity(),
        execution_basis="CODEX_PROCESS_BOUND_V1",
        resource_digest="b" * 64,
        provider_id="provider.codex",
        profile_id=profile_id,
        settings_digest="c" * 64,
        capsule=capsule,
        capsule_digest=capsule_sha256(capsule),
        manager_anchor_identity=_manager_snapshot(typed, capsule, NOW),
    )


def _typed_intent(
    capsule: RecoveryCapsuleV2,
    *,
    invocation_key: ProviderInvocationKey | None = None,
    observation_id: str | None = None,
    profile_id: str = "profile.alpha",
) -> tuple[Any, Any]:
    root = f"/user.slice/user-{capsule.runtime_uid}.slice/user@{capsule.runtime_uid}.service"
    return build_process_use_intent_v2(
        capsule,
        profile_id,
        root,
        _manager_root_identity(capsule, root),
        invocation_key=invocation_key,
        quota_observation_id=observation_id,
        intent_at=NOW,
    )


def _streams() -> AppServerStreams:
    return AppServerStreams(
        AppServerStdin(cast(Any, object())),
        AppServerReader(asyncio.StreamReader()),
        AppServerReader(asyncio.StreamReader()),
    )


def _held_profile_lock(capsule: RecoveryCapsuleV2) -> ProfileLock:
    lock = acquire_profile_lock_only(Path(capsule.profiles_root.path), "profile.alpha")
    if isinstance(lock, ProfileBusy):
        raise AssertionError("test profile lock unexpectedly busy")
    return lock


async def _joined(streams: AppServerStreams) -> object:
    client = ExternalAppServerClient(
        streams, check_outgoing=lambda _method, _params: OutgoingVerdict(True)
    )
    receipt = await client.close()
    assert receipt is not None
    return receipt


def _evidence(
    request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
    capsule: RecoveryCapsuleV2,
    streams: AppServerStreams,
) -> OwnerOperationLaunchEvidence:
    if type(request) is TaskProcessUseLaunchRequest:
        typed, parent = _typed_intent(capsule, invocation_key=request.invocation_key)
    elif type(request) is QuotaProcessUseLaunchRequest:
        typed, parent = _typed_intent(capsule, observation_id=request.observation_id)
    else:
        raise AssertionError("unsupported process-use request")
    observed = CodexObservedProcessUseV2(
        process_use_id=typed.process_use_id,
        runtime_id=typed.runtime_id,
        owner_generation=typed.owner_generation,
        capsule_digest=typed.capsule_digest,
        provider_id=typed.provider_id,
        profile_id=typed.profile_id,
        unit_name=typed.unit_name,
        manager_namespace=typed.manager_namespace,
        unit_description=expected_unit_description(
            typed.process_use_id, typed.launch_token, typed.capsule_digest
        ),
        invocation_id="0123456789abcdef0123456789abcdef",
        control_group=typed.expected_control_group,
        payload_version=2,
        resolver_version=typed.resolver_version,
        unit_slice=typed.unit_slice,
        manager_control_group_root=typed.manager_control_group_root,
        manager_control_group_root_identity=typed.manager_control_group_root_identity,
        unit_component=typed.unit_component,
        expected_control_group=typed.expected_control_group,
    )
    event_input = ProviderProcessUseEventInput(
        process_use_id=parent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=encode_observed_process_use_v2(observed, parent, typed, capsule),
        recorded_at=NOW,
    )
    event = _stored_process_use_event(event_input)
    record = _process_use_record(parent, (event,))
    placement = ProcessUseLaunchPlacement(request.request_id, "result.one", streams)
    return OwnerOperationLaunchEvidence(
        placement=placement,
        supervisor=_Supervisor(),
        supervisor_request_id=placement.request_id,
        supervisor_result_id=placement.result_id,
        typed_intent=typed,
        process_use_record=record,
        observed=observed,
        observed_event=event,
        manager_anchor_identity=_manager_snapshot(typed, capsule, NOW),
    )


def _request(
    request: ProviderExecutionRequest,
    attempt: AttemptRecord,
    capsule: RecoveryCapsuleV2,
) -> TaskProcessUseLaunchRequest:
    invocation_key = ProviderInvocationKey(
        scope=request.scope,
        attempt_id=attempt.attempt_id,
        request_id=request.request_id,
    )
    plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
    profile_lock = capsule.profiles[0].lock
    return TaskProcessUseLaunchRequest(
        request_id="owner.request.one",
        runtime_id=capsule.runtime_id,
        generation_id=str(capsule.candidate_generation),
        capsule_digest=capsule_sha256(capsule),
        provider_id="provider.codex",
        profile_id="profile.alpha",
        settings_digest="c" * 64,
        argv=("/usr/bin/codex", "app-server"),
        environment={"PATH": "/usr/bin"},
        cwd="/tmp/project",
        profile_lock=HeldProfileLockIdentity(
            profile_id="profile.alpha",
            device=profile_lock.device,
            inode=profile_lock.inode,
            uid=profile_lock.owner_uid,
            file_type=stat.S_IFREG,
            mode=profile_lock.mode,
            link_count=1,
        ),
        invocation_key=invocation_key,
        attempt_id=attempt.attempt_id,
        plan_digest=hashlib.sha256(plan.model_dump_json().encode("ascii")).hexdigest(),
    )


def _task_operation(key: Any, *, profile_id: str = "profile.alpha") -> TaskOwnerOperation:
    invocation = ProviderInvocationKey(
        scope=RunScope(project_id=key.project_id, task_id=key.task_id, run_id="run.one"),
        attempt_id="attempt.one",
        request_id="request.one",
    )
    return TaskOwnerOperation(
        task_key=key,
        invocation_key=invocation,
        attempt_id=invocation.attempt_id,
        plan_digest="d" * 64,
        profile_id=profile_id,
    )


class _TaskLock:
    def revalidate(self, _key: TaskKey) -> None:
        return None


@pytest.mark.parametrize(
    "sentinel_type", [ProductProcessUseRequestRejected, ProductProcessUseRequestCancelled]
)
async def test_handler_entered_sentinels_become_unresolved_owner_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sentinel_type: type[BaseException],
) -> None:
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    handler_calls: list[LaunchRequest] = []
    resolution_calls: list[ProcessUseResolutionRequest] = []

    async def launch_handler(
        request: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        handler_calls.append(request)
        raise sentinel_type("handler-entered sentinel")

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        resolution_calls.append(request)
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )
    key = TaskKey(project_id=PROJECT, task_id="task.sentinel")
    operation = QuotaOwnerOperation(
        task_key=key,
        observation_id="quota.observation.sentinel",
        profile_id="profile.alpha",
    )
    request = _quota_request(operation.observation_id, capsule)
    held_locks: list[ProfileLock] = []

    class DirectLaunchPump:
        def __init__(self, **kwargs: Any) -> None:
            self._launch_handler = kwargs["launch_handler"]

        async def run_with_port(self, child: Any) -> Any:
            class Channel:
                async def request_launch(
                    _self, value: LaunchRequest, *, lock_source: ProfileLock
                ) -> ProcessUseLaunchPlacement:
                    return cast(
                        ProcessUseLaunchPlacement,
                        await self_outer._launch_handler(value, lock_source),
                    )

                async def request_resolution(
                    _self,
                    value: ProcessUseResolutionRequest,
                    *,
                    session_join: Any,
                ) -> ProcessUseTerminalReply:
                    raise AssertionError("unresolved launch cannot resolve")

            self_outer = self
            return await child(Channel())

    monkeypatch.setattr(owner_operation_module, "ProductProcessUseRequestPump", DirectLaunchPump)

    async def child(port: Any) -> None:
        lock = _held_profile_lock(capsule)
        held_locks.append(lock)
        try:
            await port.request_launch(request, lock_source=lock)
        except ProductProcessUseRequestRejected as error:
            if type(error) is ProductProcessUseRequestRejected:
                lock.release()
            raise
        except ProductProcessUseRequestCancelled as error:
            if type(error) is ProductProcessUseRequestCancelled:
                lock.release()
            raise

    lease = await gate.acquire(generation)
    try:
        with pytest.raises(ProductProcessUsePumpUnresolved, match="after entry"):
            await coordinator.run_quota(
                operation,
                task_lock=_TaskLock(),
                lease=lease,
                child=child,
            )
        binding = coordinator._active_binding
        assert binding is not None and binding.unresolved
        assert binding.launch_request is request
        assert binding.profile_lock is held_locks[0]
        assert held_locks[0].held
        assert len(handler_calls) == 1
        assert resolution_calls == []
    finally:
        if held_locks and held_locks[0].held:
            held_locks[0].release()
        gate.release(lease)


async def test_pin_set_selects_exact_project_profile_per_binding(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path, include_second_profile=True)
    alpha = _pins(capsule)
    beta = _pins(capsule, profile_id="profile.beta")
    pin_set = ProductOwnerOperationPinSet(
        ((PROJECT, "profile.alpha", alpha), ("project.second", "profile.beta", beta))
    )
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)

    async def no_launch(*_args: Any) -> Any:
        pytest.fail("launch handler must not run")

    async def no_resolve(*_args: Any) -> Any:
        pytest.fail("resolution handler must not run")

    coordinator = ProductOwnerOperationCoordinator(
        generation,
        pin_set,
        no_launch,
        no_resolve,
    )
    expected = (
        (TaskKey(project_id=PROJECT, task_id="task.one"), "profile.alpha", alpha),
        (TaskKey(project_id="project.second", task_id="task.two"), "profile.beta", beta),
    )
    for key, profile_id, selected in expected:

        async def child(_port: Any, *, expected_pins: ProductOwnerOperationPins = selected) -> None:
            binding = coordinator._active_binding
            assert binding is not None
            assert binding.pins is expected_pins

        lease = await gate.acquire(generation)
        try:
            await coordinator.run_task(
                _task_operation(key, profile_id=profile_id),
                task_lock=_TaskLock(),
                lease=lease,
                child=child,
            )
        finally:
            gate.release(lease)
    assert coordinator._pins is pin_set
    assert pin_set.entries == (
        (PROJECT, "profile.alpha", alpha),
        ("project.second", "profile.beta", beta),
    )


async def test_quota_operation_resolves_pins_by_enclosing_project_and_profile(
    tmp_path: Path,
) -> None:
    capsule = _capsule(tmp_path, include_second_profile=True)
    alpha = _pins(capsule)
    beta = _pins(capsule, profile_id="profile.beta")
    pin_set = ProductOwnerOperationPinSet(
        ((PROJECT, "profile.alpha", alpha), ("project.second", "profile.beta", beta))
    )
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)

    async def no_launch(*_args: Any) -> Any:
        pytest.fail("launch handler must not run")

    async def no_resolve(*_args: Any) -> Any:
        pytest.fail("resolution handler must not run")

    coordinator = ProductOwnerOperationCoordinator(generation, pin_set, no_launch, no_resolve)
    key = TaskKey(project_id="project.second", task_id="task.quota")

    async def child(_port: Any) -> None:
        binding = coordinator._active_binding
        assert binding is not None
        assert binding.pins is beta

    lease = await gate.acquire(generation)
    try:
        await coordinator.run_quota(
            QuotaOwnerOperation(
                task_key=key,
                observation_id="quota.observation.second",
                profile_id="profile.beta",
            ),
            task_lock=_TaskLock(),
            lease=lease,
            child=child,
        )
    finally:
        gate.release(lease)
    assert coordinator._pins is pin_set


@pytest.mark.parametrize(
    ("project_id", "profile_id"),
    (("project.missing", "profile.alpha"), (PROJECT, "profile.beta")),
)
async def test_pin_set_refuses_missing_project_profile_before_child_or_handlers(
    tmp_path: Path, project_id: str, profile_id: str
) -> None:
    capsule = _capsule(tmp_path, include_second_profile=True)
    alpha = _pins(capsule)
    beta = _pins(capsule, profile_id="profile.beta")
    pin_set = ProductOwnerOperationPinSet(
        ((PROJECT, "profile.alpha", alpha), ("project.second", "profile.beta", beta))
    )
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    handler_calls: list[str] = []

    async def launch_handler(*_args: Any) -> Any:
        handler_calls.append("launch")

    async def resolution_handler(*_args: Any) -> Any:
        handler_calls.append("resolve")

    coordinator = ProductOwnerOperationCoordinator(
        generation,
        pin_set,
        launch_handler,
        resolution_handler,
    )
    child_calls: list[bool] = []
    key = TaskKey(project_id=project_id, task_id="task.foreign")
    lease = await gate.acquire(generation)
    try:

        async def child(_port: Any) -> None:
            child_calls.append(True)

        with pytest.raises(ProductOwnerOperationError, match="Project/profile"):
            await coordinator.run_task(
                _task_operation(key, profile_id=profile_id),
                task_lock=_TaskLock(),
                lease=lease,
                child=child,
            )
    finally:
        gate.release(lease)
    assert child_calls == []
    assert handler_calls == []
    assert coordinator._active_binding is None


def test_pin_set_rejects_duplicate_and_capsule_mismatched_entries(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path, include_second_profile=True)
    alpha = _pins(capsule)
    with pytest.raises(ProductOwnerOperationError, match="duplicate"):
        ProductOwnerOperationPinSet(
            ((PROJECT, "profile.alpha", alpha), (PROJECT, "profile.alpha", alpha))
        )
    with pytest.raises(ProductOwnerOperationError, match="profile differs"):
        ProductOwnerOperationPinSet(((PROJECT, "profile.beta", alpha),))
    with pytest.raises(ProductOwnerOperationError, match="omits"):
        ProductOwnerOperationPinSet(((PROJECT, "profile.alpha", alpha),))
    (tmp_path / "other").mkdir()
    other_capsule = _capsule(tmp_path / "other", include_second_profile=True)
    with pytest.raises(ProductOwnerOperationError, match="generation identities"):
        ProductOwnerOperationPinSet(
            (
                (PROJECT, "profile.alpha", alpha),
                ("project.second", "profile.beta", _pins(other_capsule, profile_id="profile.beta")),
            )
        )


def _ambiguous_owner_child(root: str, connection: Any) -> None:
    asyncio.run(_run_ambiguous_owner_child(Path(root), connection))


async def _run_ambiguous_owner_child(root: Path, connection: Any) -> None:
    env = make_env(root)
    capsule = _capsule(root)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    errors: list[BaseException] = []

    async def launch_handler(
        _value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        connection.send("launch_handler_started")
        raise RuntimeError("simulated ambiguous launch result")

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    async def observer(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> Any:
        from agent_harness.core.product_runner import _OWNER_VISIT

        assert owner_process_use_port is not None
        assert _OWNER_VISIT.get() is None
        channel = owner_process_use_port._channel
        assert not any(
            hasattr(channel, name)
            for name in ("coordinator", "binding", "task_lock", "lease", "owner_task")
        )
        assert owner_process_use_observation_id.startswith("quota.observation.")
        return reading("AVAILABLE")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )
    env.runner = env.new_runner(
        quota_observer=observer,
        process_use_gate=gate,
        process_use_generation=str(capsule.candidate_generation),
        owner_operation_coordinator=coordinator,
    )
    key = await _submit_and_queue(
        env,
        lambda context: _ProcessRequestAdapter(context, env, capsule, errors),
    )
    visit = asyncio.create_task(env.runner.run(key), name="ambiguous-owner-operation")
    for _ in range(300):
        await asyncio.sleep(0.01)
        try:
            with env.runner._lock(key):
                lock_held = False
        except RunnerBusy:
            lock_held = True
        if lock_held and gate._active_lease is not None and not visit.done():
            await asyncio.sleep(0.05)
            if gate._active_lease is not None and not visit.done():
                connection.send(
                    (
                        "retained",
                        gate._active_lease._owner_task is visit,
                        lock_held,
                        not visit.done(),
                    )
                )
                await asyncio.Event().wait()
    connection.send(("not_retained", visit.done(), errors))


def _quota_request(observation_id: str, capsule: RecoveryCapsuleV2) -> QuotaProcessUseLaunchRequest:
    profile_lock = capsule.profiles[0].lock
    return QuotaProcessUseLaunchRequest(
        request_id="owner.quota.request",
        runtime_id=capsule.runtime_id,
        generation_id=str(capsule.candidate_generation),
        capsule_digest=capsule_sha256(capsule),
        provider_id="provider.codex",
        profile_id="profile.alpha",
        settings_digest="c" * 64,
        argv=("/usr/bin/codex", "app-server"),
        environment={"PATH": "/usr/bin"},
        cwd="/tmp/project",
        profile_lock=HeldProfileLockIdentity(
            profile_id="profile.alpha",
            device=profile_lock.device,
            inode=profile_lock.inode,
            uid=profile_lock.owner_uid,
            file_type=stat.S_IFREG,
            mode=profile_lock.mode,
            link_count=1,
        ),
        observation_id=observation_id,
    )


async def test_quota_launch_evidence_keeps_quota_identity_separate_from_task(
    tmp_path: Path,
) -> None:
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    request = _quota_request("quota.observation.bound", capsule)
    evidence = _evidence(request, capsule, _streams())
    key = TaskKey(project_id=PROJECT, task_id="task.one")

    evidence.validate_for(
        pins,
        QuotaOwnerOperation(
            task_key=key,
            observation_id=request.observation_id,
            profile_id=request.profile_id,
        ),
    )
    with pytest.raises(ProductOwnerOperationError, match="quota observation"):
        evidence.validate_for(
            pins,
            QuotaOwnerOperation(
                task_key=key,
                observation_id="quota.observation.foreign",
                profile_id=request.profile_id,
            ),
        )
    with pytest.raises(ProductOwnerOperationError, match="Task operation"):
        evidence.validate_for(pins, _task_operation(key))


async def _submit_and_queue(env: RunnerEnv, adapter_factory: Any) -> Any:
    key = await submit(env)
    env.factory_queue.append(adapter_factory)
    return key


async def test_task_operation_cancellation_keeps_runner_lease_and_task_lock_until_resolution(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    streams = _streams()
    resolution_seen = asyncio.Event()
    release_resolution = asyncio.Event()
    requests: list[TaskProcessUseLaunchRequest] = []
    request_errors: list[BaseException] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        assert type(value) is TaskProcessUseLaunchRequest
        requests.append(value)
        return _evidence(value, capsule, streams)

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        assert value.resolution == "ABORT"
        resolution_seen.set()
        await release_resolution.wait()
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    async def observer(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> Any:
        assert owner_process_use_port is not None
        assert owner_process_use_observation_id.startswith("quota.observation.")
        return reading("AVAILABLE")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )
    env.runner = env.new_runner(
        quota_observer=observer,
        process_use_gate=gate,
        process_use_generation=str(capsule.candidate_generation),
        owner_operation_coordinator=coordinator,
    )
    key = await _submit_and_queue(
        env,
        lambda context: _ProcessRequestAdapter(context, env, capsule, request_errors),
    )
    visit = asyncio.create_task(env.runner.run(key), name="owner-operation-runner")
    for _ in range(200):
        if requests:
            break
        await asyncio.sleep(0.01)
    if not requests and visit.done():
        await visit
    assert requests, request_errors
    visit.cancel()
    await resolution_seen.wait()

    assert not visit.done()
    assert gate._active_lease is not None
    assert gate._active_lease._owner_task is visit
    with pytest.raises(RunnerBusy):
        await env.runner.run(key)
    release_resolution.set()
    with pytest.raises(asyncio.CancelledError):
        await visit
    assert gate._active_lease is None


async def test_due_quota_observer_registers_its_operation_to_the_locked_task(
    tmp_path: Path,
) -> None:
    settings = ProductRunnerSettings(quota_backoff_seconds=1, quota_backoff_max_seconds=1)
    env = make_env(
        tmp_path,
        profiles=("alpha",),
        default_reading=reading("EXHAUSTED"),
        settings=settings,
    )
    key = await submit(env)
    assert (await env.runner.run(key)).status == "WAITING_FOR_QUOTA"
    wait = await env.runner.quota_wait(key)
    assert wait is not None
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    streams = _streams()
    registered_ids: list[str] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        assert type(value) is QuotaProcessUseLaunchRequest
        return _evidence(value, capsule, streams)

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )

    async def observer(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> Any:
        registered_ids.append(owner_process_use_observation_id)
        request = _quota_request(owner_process_use_observation_id, capsule)
        lock = _held_profile_lock(capsule)
        try:
            placement = await owner_process_use_port.request_launch(request, lock_source=lock)
            receipt = await _joined(placement.streams)
            await owner_process_use_port.request_resolution(
                ProcessUseResolutionRequest(placement.request_id, placement.result_id, "FINISH"),
                session_join=receipt,
            )
        finally:
            lock.release()
        return reading("EXHAUSTED")

    due = wait.next_check_at + timedelta(seconds=1)
    env.runner = env.new_runner(
        clock=lambda: due,
        quota_observer=observer,
        process_use_gate=gate,
        process_use_generation=str(capsule.candidate_generation),
        owner_operation_coordinator=coordinator,
    )
    result = await env.runner.visit_due_quota_wait(key)
    assert result is not None and result.status == "WAITING_FOR_QUOTA"
    assert len(registered_ids) == 1
    assert registered_ids[0].startswith("quota.observation.")
    assert gate._active_lease is None


async def test_process_bound_quota_refuses_observer_without_owner_port(
    tmp_path: Path,
) -> None:
    settings = ProductRunnerSettings(quota_backoff_seconds=1, quota_backoff_max_seconds=1)
    env = make_env(
        tmp_path,
        profiles=("alpha",),
        default_reading=reading("EXHAUSTED"),
        settings=settings,
    )
    key = await submit(env)
    assert (await env.runner.run(key)).status == "WAITING_FOR_QUOTA"
    wait = await env.runner.quota_wait(key)
    assert wait is not None
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    observer_calls: list[str] = []

    async def launch_handler(
        _value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        raise AssertionError("incompatible observer must not launch a process")

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )

    async def incompatible_observer(_profile_id: str) -> Any:
        observer_calls.append(_profile_id)
        return reading("AVAILABLE")

    due = wait.next_check_at + timedelta(seconds=1)
    env.runner = env.new_runner(
        clock=lambda: due,
        quota_observer=incompatible_observer,
        process_use_gate=gate,
        process_use_generation=str(capsule.candidate_generation),
        owner_operation_coordinator=coordinator,
    )
    result = await env.runner.visit_due_quota_wait(key)
    assert result is not None
    assert observer_calls == []
    assert gate._active_lease is None


@pytest.mark.parametrize(
    "mismatch",
    ("runtime", "generation", "capsule", "provider", "profile", "settings", "profile_lock"),
)
async def test_foreign_quota_pins_are_rejected_before_launch_handler(
    tmp_path: Path, mismatch: str
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    launch_calls: list[LaunchRequest] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        launch_calls.append(value)
        return _evidence(value, capsule, _streams())

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )
    original_request = _quota_request("quota.observation.expected", capsule)
    if mismatch == "runtime":
        bad_request = replace(original_request, runtime_id="runtime.foreign")
    elif mismatch == "generation":
        bad_request = replace(original_request, generation_id="4")
    elif mismatch == "capsule":
        bad_request = replace(original_request, capsule_digest="e" * 64)
    elif mismatch == "provider":
        bad_request = replace(original_request, provider_id="provider.foreign")
    elif mismatch == "profile":
        bad_profile_lock = replace(original_request.profile_lock, profile_id="profile.foreign")
        bad_request = replace(
            original_request,
            profile_id="profile.foreign",
            profile_lock=bad_profile_lock,
        )
    elif mismatch == "settings":
        bad_request = replace(original_request, settings_digest="f" * 64)
    else:
        bad_profile_lock = replace(
            original_request.profile_lock, inode=original_request.profile_lock.inode + 1
        )
        bad_request = replace(original_request, profile_lock=bad_profile_lock)

    async def child(port: Any) -> Any:
        lock = _held_profile_lock(capsule)
        try:
            return await port.request_launch(bad_request, lock_source=lock)
        finally:
            lock.release()

    with env.runner._lock(key) as task_lock:
        lease = await gate.acquire(generation)
        try:
            with pytest.raises(ProductProcessUseRequestRejected, match="differs"):
                await coordinator.run_quota(
                    QuotaOwnerOperation(
                        task_key=key,
                        observation_id="quota.observation.expected",
                        profile_id="profile.alpha",
                    ),
                    task_lock=task_lock,
                    lease=lease,
                    child=child,
                )
            assert launch_calls == []
        finally:
            gate.release(lease)


async def test_ineligible_credential_rejects_before_launch_handler(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path, eligible=False)
    seed_present_unverified(Path(capsule.profiles_root.path), "profile.alpha")
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    launch_calls: list[LaunchRequest] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        launch_calls.append(value)
        return _evidence(value, capsule, _streams())

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )
    request = _quota_request("quota.observation.ineligible", capsule)

    async def child(port: Any) -> Any:
        lock = _held_profile_lock(capsule)
        try:
            return await port.request_launch(request, lock_source=lock)
        finally:
            lock.release()

    with env.runner._lock(key) as task_lock:
        lease = await gate.acquire(generation)
        try:
            with pytest.raises(ProductProcessUseRequestRejected, match="not eligible"):
                await coordinator.run_quota(
                    QuotaOwnerOperation(
                        task_key=key,
                        observation_id=request.observation_id,
                        profile_id="profile.alpha",
                    ),
                    task_lock=task_lock,
                    lease=lease,
                    child=child,
                )
            assert launch_calls == []
        finally:
            gate.release(lease)


async def test_closed_admission_rejects_before_launch_handler(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    launch_calls: list[LaunchRequest] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        launch_calls.append(value)
        return _evidence(value, capsule, _streams())

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )
    request = _quota_request("quota.observation.closed", capsule)

    async def child(port: Any) -> Any:
        lock = _held_profile_lock(capsule)
        try:
            return await port.request_launch(request, lock_source=lock)
        finally:
            lock.release()

    with env.runner._lock(key) as task_lock:
        lease = await gate.acquire(generation)
        await gate.close_admission(generation)
        try:
            with pytest.raises(ProductProcessUseRequestRejected, match="admission"):
                await coordinator.run_quota(
                    QuotaOwnerOperation(
                        task_key=key,
                        observation_id=request.observation_id,
                        profile_id="profile.alpha",
                    ),
                    task_lock=task_lock,
                    lease=lease,
                    child=child,
                )
            assert launch_calls == []
            assert gate._active_lease is lease
            task_lock.revalidate(key)
        finally:
            gate.release(lease)


async def test_cancellation_waiting_for_admission_unwinds_without_launch_or_retention(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)
    gate = ProductProcessUseGate(generation)
    request_started = asyncio.Event()
    launch_calls: list[LaunchRequest] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        launch_calls.append(value)
        return _evidence(value, capsule, _streams())

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    async def observer(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> Any:
        assert owner_process_use_port is not None
        assert owner_process_use_observation_id.startswith("quota.observation.")
        return reading("AVAILABLE")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )

    class WaitingAdapter(FakeProviderAdapter):
        def __init__(self, context: Any) -> None:
            super().__init__(fixture_test_only=True)
            self._context = context

        async def execute(
            self,
            request: ProviderExecutionRequest,
            snapshot: Any,
            attempt: AttemptRecord,
            *,
            cancellation: asyncio.Event | None = None,
            authorizer: Any = None,
            actions: tuple[Any, ...] = (),
            dispatch_handoff: Any = None,
        ) -> Any:
            lock = _held_profile_lock(capsule)
            try:
                request_started.set()
                process_request = _request(request, attempt, capsule)
                port = self._context.owner_process_use_port
                assert port is not None
                await port.request_launch(process_request, lock_source=lock)
            finally:
                lock.release()
            return await super().execute(
                request,
                snapshot,
                attempt,
                cancellation=cancellation,
                authorizer=authorizer,
                actions=actions,
                dispatch_handoff=dispatch_handoff,
            )

    env.factory_queue.append(lambda context: WaitingAdapter(context))
    env.runner = env.new_runner(
        quota_observer=observer,
        process_use_gate=gate,
        process_use_generation=generation,
        owner_operation_coordinator=coordinator,
    )
    await gate._admission_lock.acquire()
    visit = asyncio.create_task(env.runner.run(key), name="cancel-before-launch-admission")
    try:
        await asyncio.wait_for(request_started.wait(), timeout=2)
        await asyncio.sleep(0.05)
        visit.cancel()
    finally:
        gate._admission_lock.release()
    with pytest.raises(asyncio.CancelledError):
        await visit
    assert launch_calls == []
    assert gate._active_lease is None
    with env.runner._lock(key):
        pass


async def test_coordinator_refuses_foreign_owner_and_mismatched_task_lock(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))

    async def launch_handler(
        _value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        raise AssertionError("invalid owner binding must not reach launch")

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )
    with env.runner._lock(key) as task_lock:
        lease = await gate.acquire(str(capsule.candidate_generation))
        try:
            wrong_key = env.key(task_id="task.other")
            with pytest.raises(RunnerRefused, match="different Task"):
                await coordinator.run_task(
                    _task_operation(wrong_key),
                    task_lock=task_lock,
                    lease=lease,
                    child=lambda _port: asyncio.sleep(0),
                )

            foreign = asyncio.create_task(
                coordinator.run_task(
                    _task_operation(key),
                    task_lock=task_lock,
                    lease=lease,
                    child=lambda _port: asyncio.sleep(0),
                )
            )
            with pytest.raises(ProductOwnerOperationError, match="share the owner task"):
                await foreign
            assert gate._active_lease is lease
            task_lock.revalidate(key)
        finally:
            gate.release(lease)


async def test_coordinator_refuses_expired_task_lock_and_wrong_generation_lease(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    generation = str(capsule.candidate_generation)

    async def launch_handler(
        _value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        raise AssertionError("invalid owner resources must not reach launch")

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        generation, pins, launch_handler, resolution_handler
    )
    with env.runner._lock(key) as expired_lock:
        expired_lock.revalidate(key)
    gate = ProductProcessUseGate(generation)
    lease = await gate.acquire(generation)
    try:
        with pytest.raises(RunnerRefused, match="no longer held"):
            await coordinator.run_task(
                _task_operation(key),
                task_lock=expired_lock,
                lease=lease,
                child=lambda _port: asyncio.sleep(0),
            )
    finally:
        gate.release(lease)

    wrong_gate = ProductProcessUseGate("another-generation")
    wrong_lease = await wrong_gate.acquire("another-generation")
    try:
        with env.runner._lock(key) as task_lock:
            with pytest.raises(ProductOwnerOperationError, match="another generation"):
                await coordinator.run_task(
                    _task_operation(key),
                    task_lock=task_lock,
                    lease=wrong_lease,
                    child=lambda _port: asyncio.sleep(0),
                )
    finally:
        wrong_gate.release(wrong_lease)


async def test_task_binding_rejects_quota_launch_substitution(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    launch_calls: list[LaunchRequest] = []

    async def launch_handler(
        value: LaunchRequest, _lock: ProfileLock
    ) -> OwnerOperationLaunchEvidence:
        launch_calls.append(value)
        return _evidence(value, capsule, _streams())

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        return ProcessUseTerminalReply(value.request_id, value.result_id, "RESOLVED")

    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation), pins, launch_handler, resolution_handler
    )

    async def substitute(port: Any) -> Any:
        lock = _held_profile_lock(capsule)
        try:
            return await port.request_launch(
                _quota_request("quota.observation.foreign", capsule), lock_source=lock
            )
        finally:
            lock.release()

    with env.runner._lock(key) as task_lock:
        lease = await gate.acquire(str(capsule.candidate_generation))
        try:
            with pytest.raises(ProductProcessUsePumpError, match="launch request kind"):
                await coordinator.run_task(
                    _task_operation(key),
                    task_lock=task_lock,
                    lease=lease,
                    child=substitute,
                )
            assert launch_calls == []
        finally:
            gate.release(lease)


async def test_process_use_lease_releases_before_task_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    capsule = _capsule(tmp_path)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    env.runner = env.new_runner(
        process_use_gate=gate,
        process_use_generation=str(capsule.candidate_generation),
    )
    env.factory_queue.append(env.fake("SUCCESS"))
    events: list[str] = []
    original_lock = env.runner._lock

    @contextlib.contextmanager
    def tracked_lock(task_key: Any) -> Any:
        with original_lock(task_key) as capability:
            yield capability
        events.append("task_lock_released")

    original_release = gate.release

    def tracked_release(lease: Any) -> None:
        events.append("process_use_lease_released")
        original_release(lease)

    monkeypatch.setattr(env.runner, "_lock", tracked_lock)
    monkeypatch.setattr(gate, "release", tracked_release)
    outcome = await env.runner.run(key)
    assert outcome.status in {
        "WAITING_FOR_APPROVAL",
        "WAITING_FOR_REVIEW",
        "COMPLETED",
        "WAITING_FOR_QUOTA",
    }
    assert events == ["process_use_lease_released", "task_lock_released"]


def test_ambiguous_launch_before_placement_retains_owner_resources_until_process_death(
    tmp_path: Path,
) -> None:
    context = multiprocessing.get_context("fork")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(
        target=_ambiguous_owner_child,
        args=(str(tmp_path), send),
        name="ambiguous-owner-retention-probe",
    )
    process.start()
    send.close()
    try:
        assert receive.poll(10), "launch handler was not reached"
        assert receive.recv() == "launch_handler_started"
        assert receive.poll(10), "owner did not report its unresolved retained state"
        assert receive.recv() == ("retained", True, True, True)
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=10)
        receive.close()
    assert not process.is_alive()


class _ProcessRequestAdapter(FakeProviderAdapter):
    def __init__(
        self,
        context: Any,
        env: RunnerEnv,
        capsule: RecoveryCapsuleV2,
        errors: list[BaseException],
    ) -> None:
        super().__init__(fixture_test_only=True)
        self._context = context
        self._capsule = capsule
        self._errors = errors

    async def execute(
        self,
        request: ProviderExecutionRequest,
        _snapshot: Any,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: Any = None,
        actions: tuple[Any, ...] = (),
        dispatch_handoff: Any = None,
    ) -> Any:
        from agent_harness.core.product_runner import _OWNER_VISIT

        port = self._context.owner_process_use_port
        assert port is not None
        assert _OWNER_VISIT.get() is None
        channel = port._channel
        assert not any(
            hasattr(channel, name)
            for name in ("coordinator", "binding", "task_lock", "lease", "owner_task")
        )
        process_request = _request(request, attempt, self._capsule)
        lock = _held_profile_lock(self._capsule)
        try:
            placement = await port.request_launch(process_request, lock_source=lock)
        except BaseException as error:
            self._errors.append(error)
            lock.release()
            raise
        try:
            await asyncio.Event().wait()
        finally:
            receipt = await _joined(placement.streams)
            await port.request_resolution(
                ProcessUseResolutionRequest(placement.request_id, placement.result_id, "ABORT"),
                session_join=receipt,
            )
            lock.release()
        return await super().execute(
            request,
            _snapshot,
            attempt,
            cancellation=cancellation,
            authorizer=authorizer,
            actions=actions,
            dispatch_handoff=dispatch_handoff,
        )


@pytest.mark.asyncio
async def test_owner_visit_finalizer_runs_before_generation_lease_release(
    tmp_path: Path,
) -> None:
    capsule = _capsule(tmp_path)
    pins = _pins(capsule)
    gate = ProductProcessUseGate(str(capsule.candidate_generation))
    lease = await gate.acquire(str(capsule.candidate_generation))
    owner = asyncio.current_task()
    assert owner is not None
    key = TaskKey(project_id=PROJECT, task_id="task.owner-finalizer")
    task_lock = object()
    invocation_key = ProviderInvocationKey(
        scope=RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.finalizer"),
        attempt_id="attempt.finalizer",
        request_id="request.finalizer",
    )
    operation = TaskOwnerOperation(
        task_key=key,
        invocation_key=invocation_key,
        attempt_id=invocation_key.attempt_id,
        plan_digest="d" * 64,
        profile_id="profile.alpha",
    )
    coordinator = ProductOwnerOperationCoordinator(
        str(capsule.candidate_generation),
        pins,
        cast(Any, lambda *_args: asyncio.sleep(0)),
        cast(Any, lambda *_args: asyncio.sleep(0)),
    )
    binding = _OwnerOperationBinding(
        owner_task=owner,
        task_key=key,
        task_lock=task_lock,
        lease=lease,
        generation=str(capsule.candidate_generation),
        pins=pins,
        kind="TASK",
        operation=operation,
    )
    coordinator._completed_task_cleanup = binding
    finalized: list[bool] = []

    async def finalize() -> None:
        assert gate._active_lease is lease
        finalized.append(True)

    coordinator._register_owner_visit_finalizer(binding, key, task_lock, lease, finalize)
    await coordinator._finish_owner_visit(key, task_lock, lease)

    assert finalized == [True]
    assert gate._active_lease is lease
    assert coordinator._completed_task_cleanup is None
    gate.release(lease)
    assert gate._active_lease is None
