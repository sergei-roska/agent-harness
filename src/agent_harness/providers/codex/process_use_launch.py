"""Offline-capable journal-first launch coordinator for Codex process scopes."""

from __future__ import annotations

import asyncio
import hashlib
import os
import signal
import threading
from _thread import LockType
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    ScopeLaunch,
    _await_join,
    build_scope_argv,
    list_profile_units,
)
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PrelaunchManagerRoot,
    prelaunch_manager_root,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_use import (
    CodexObservedProcessUseV2,
    ProcessUseUnitIdentity,
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    build_process_use_intent_v2,
    decode_process_use_intent_v2,
    encode_observed_process_use_v2,
    expected_unit_description,
    new_process_use_unit_identity,
    validate_process_use_intent_v2,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.unit_observer import observe_exact_unit
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderInvocationKey,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
)

_ProcessCreatedCallback = Callable[[asyncio.subprocess.Process], None]


@dataclass
class ProcessUseLaunchContext:
    """Explicit per-launch capsule, journal lane and one preselected random unit identity."""

    capsule: RecoveryCapsuleV2
    journal: ProcessUseJournalStore
    identity: ProcessUseUnitIdentity
    invocation_key: ProviderInvocationKey | None = None
    quota_observation_id: str | None = None
    expected_manager_anchor_identity: ManagerAnchorSnapshot | None = None
    offline_composition: object | None = None
    _used: bool = False
    _use_lock: LockType = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._use_lock = threading.Lock()
        if type(self.capsule) is not RecoveryCapsuleV2:
            raise ValueError("process-use launch requires an exact V2 capsule")
        if (self.invocation_key is None) == (self.quota_observation_id is None):
            raise ValueError("process-use launch needs exactly one Task or quota identity")
        if (
            self.expected_manager_anchor_identity is not None
            and type(self.expected_manager_anchor_identity) is not ManagerAnchorSnapshot
        ):
            raise ValueError("expected manager anchor identity is invalid")
        if (
            not callable(getattr(self.journal, "create_process_use_intent", None))
            or not callable(getattr(self.journal, "append_process_use_event", None))
            or not callable(getattr(self.journal, "get_process_use", None))
        ):
            raise ValueError("process-use journal context is incomplete")

    def claim_once(self) -> None:
        """Prevent a launch context from being replayed or adopted by another call."""
        with self._use_lock:
            if self._used:
                raise ValueError("process-use launch context has already been consumed")
            self._used = True


def new_task_launch_context(
    capsule: RecoveryCapsuleV2,
    journal: ProcessUseJournalStore,
    invocation_key: ProviderInvocationKey,
    profile_id: str,
    *,
    expected_manager_anchor_identity: ManagerAnchorSnapshot | None = None,
    offline_composition: object | None = None,
) -> ProcessUseLaunchContext:
    return ProcessUseLaunchContext(
        capsule,
        journal,
        new_process_use_unit_identity(profile_id),
        invocation_key=invocation_key,
        expected_manager_anchor_identity=expected_manager_anchor_identity,
        offline_composition=offline_composition,
    )


def new_quota_launch_context(
    capsule: RecoveryCapsuleV2,
    journal: ProcessUseJournalStore,
    quota_observation_id: str,
    profile_id: str,
    *,
    expected_manager_anchor_identity: ManagerAnchorSnapshot | None = None,
    offline_composition: object | None = None,
) -> ProcessUseLaunchContext:
    return ProcessUseLaunchContext(
        capsule,
        journal,
        new_process_use_unit_identity(profile_id),
        quota_observation_id=quota_observation_id,
        expected_manager_anchor_identity=expected_manager_anchor_identity,
        offline_composition=offline_composition,
    )


async def _spawn_without_stop_authority(
    scope: ScopeLaunch,
    argv: Sequence[str],
    env: Mapping[str, str],
    cwd: str,
    description: str,
    limit: int,
    _on_spawn: _ProcessCreatedCallback | None = None,
) -> asyncio.subprocess.Process:
    settings = scope.settings
    launcher_env = settings.launcher_environment()
    for binary in (settings.systemd_run, settings.env_binary):
        if not (binary.is_file() and os.access(binary, os.X_OK)):
            raise LaunchBoundaryUnavailableError(
                "a pinned scope launcher executable is unavailable"
            )
    command = build_scope_argv(scope, argv, env, description=description)
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=launcher_env,
            cwd=cwd,
            start_new_session=True,
            pass_fds=(scope.lock.fd,),
            limit=limit,
        )
    except (OSError, ValueError):
        raise LaunchBoundaryUnavailableError("systemd-run could not be started") from None
    try:
        if _on_spawn is not None:
            _on_spawn(process)
        await _await_join(process, scope)
    except BaseException as error:
        await _kill_spawned_group(process, settings.kill_wait)
        if isinstance(error, asyncio.CancelledError):
            raise
        raise LaunchBoundaryUnavailableError(
            "scope join was not confirmed; retained process-use intent remains unresolved",
            contained=False,
        ) from error
    return process


async def _kill_spawned_group(process: asyncio.subprocess.Process, timeout: float) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        async with asyncio.timeout(timeout):
            await process.wait()
    except BaseException:
        pass


def _check_scope_context(
    scope: ScopeLaunch,
    context: ProcessUseLaunchContext,
    argv: Sequence[str],
) -> None:
    capsule = context.capsule
    if scope.launch_id != context.identity.launch_token:
        raise LaunchBoundaryUnavailableError("scope launch token differs from its journal context")
    codex = next((item for item in capsule.executables if item.name == "codex"), None)
    if not argv or codex is None or str(Path(argv[0])) != codex.identity.physical.path:
        raise LaunchBoundaryUnavailableError("Codex executable differs from the retained capsule")
    if (
        str(scope.settings.systemd_run) != capsule.scope.systemd_run
        or str(scope.settings.systemctl) != capsule.scope.systemctl
        or str(scope.settings.env_binary) != capsule.scope.env_binary
        or scope.settings.launcher_path != capsule.scope.launcher_path
        or scope.settings.runtime_dir is None
        or scope.settings.runtime_dir != Path(capsule.runtime_dir.path)
        or scope.settings.cgroup_root != Path(capsule.cgroup_root.path)
        or scope.settings.command_timeout != capsule.scope.command_timeout
        or scope.settings.stop_timeout != capsule.scope.stop_timeout
        or scope.settings.kill_wait != capsule.scope.kill_wait
        or scope.settings.join_timeout != capsule.scope.join_timeout
        or scope.settings.poll_interval != capsule.scope.poll_interval
    ):
        raise LaunchBoundaryUnavailableError("scope settings differ from the retained capsule")
    profile = next(
        (item for item in capsule.profiles if item.profile_id == scope.lock.profile_id), None
    )
    if profile is None:
        raise LaunchBoundaryUnavailableError("scope profile is absent from the retained capsule")
    lock_stat = os.fstat(scope.lock.fd)
    if profile.lock.path != str(scope.lock.path) or (
        lock_stat.st_dev,
        lock_stat.st_ino,
        lock_stat.st_uid,
        lock_stat.st_mode & 0o777,
    ) != (
        profile.lock.device,
        profile.lock.inode,
        profile.lock.owner_uid,
        profile.lock.mode,
    ):
        raise LaunchBoundaryUnavailableError("held profile lock differs from the retained capsule")


async def journaled_spawn_scoped(
    scope: ScopeLaunch,
    argv: Sequence[str],
    env: Mapping[str, str],
    cwd: str,
    *,
    limit: int = 2**16,
    _manager_capture: Callable[..., AbstractAsyncContextManager[PrelaunchManagerRoot]] = (
        prelaunch_manager_root
    ),
    _unit_inventory: Callable[..., Awaitable[tuple[str, ...]]] | None = None,
    _unit_observer: Callable[..., Awaitable[object]] = observe_exact_unit,
    _spawn: Callable[..., Awaitable[asyncio.subprocess.Process]] = _spawn_without_stop_authority,
    _on_spawn: _ProcessCreatedCallback | None = None,
) -> asyncio.subprocess.Process:
    """Persist and read back the exact typed intent before creating a provider scope."""
    context = scope.process_use_context
    if not isinstance(context, ProcessUseLaunchContext):
        raise LaunchBoundaryUnavailableError("process-use launch context is missing or invalid")
    try:
        context.claim_once()
    except ValueError as error:
        raise LaunchBoundaryUnavailableError(
            "process-use launch context cannot be replayed"
        ) from error
    _check_scope_context(scope, context, argv)
    capsule = context.capsule
    offline_composition = context.offline_composition
    fake_composition_selected = False
    offline_test_composition: ProductOfflineComposition | None = None
    if offline_composition is not None:
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
        from agent_harness.runtime.product_offline_composition import (
            ProductOfflineComposition,
        )
        from agent_harness.runtime.product_systemd_fake_composition import (
            ProductSystemdFakeComposition,
        )

        if type(offline_composition) is ProductOfflineComposition:
            fake_composition_selected = True
            offline_test_composition = offline_composition
            offline_composition.validate_process_use(scope, argv, env, cwd)
            offline_composition.prepare_profile_inventory(capsule, scope.lock.profile_id)
            _manager_capture = offline_composition.capture_manager

            async def unit_inventory(settings: Any, profile_id: str) -> tuple[str, ...]:
                return await offline_composition.observe_profile_units(
                    settings, profile_id, capsule
                )

            _unit_inventory = unit_inventory
            _unit_observer = offline_composition.observe_exact_unit
            _spawn = offline_composition.spawn_fake_app_server
        elif type(offline_composition) is ProductSystemdFakeComposition:
            offline_composition.validate_process_use(scope, argv, env, cwd)
        elif type(offline_composition) is ProductLiveCodexComposition:
            offline_composition.validate_process_use(scope, argv, env, cwd)
        else:
            raise LaunchBoundaryUnavailableError("offline process-use composition is invalid")
    verify_capsule_physical_identities(capsule)
    inventory = list_profile_units if _unit_inventory is None else _unit_inventory
    existing_units = await inventory(scope.settings, scope.lock.profile_id)
    if existing_units:
        raise LaunchBoundaryUnavailableError(
            "an existing profile scope prevents a journaled launch", contained=False
        )
    now = datetime.now(UTC)
    async with _manager_capture(capsule) as manager_root:
        if not isinstance(manager_root, PrelaunchManagerRoot):
            raise LaunchBoundaryUnavailableError("prelaunch manager capture returned invalid data")
        expected_anchor = context.expected_manager_anchor_identity
        if expected_anchor is not None:
            captured_anchor = manager_root.anchor.before
            if not same_retained_manager_identity(captured_anchor, expected_anchor):
                raise LaunchBoundaryUnavailableError(
                    "prelaunch manager identity differs from the retained owner pin"
                )
        if context.invocation_key is not None:
            typed_intent, parent = build_process_use_intent_v2(
                capsule,
                scope.lock.profile_id,
                manager_root.control_group,
                manager_root.physical_identity,
                invocation_key=context.invocation_key,
                intent_at=now,
                identity=context.identity,
            )
        else:
            if context.quota_observation_id is None:
                raise LaunchBoundaryUnavailableError("quota observation identity is missing")
            typed_intent, parent = build_process_use_intent_v2(
                capsule,
                scope.lock.profile_id,
                manager_root.control_group,
                manager_root.physical_identity,
                quota_observation_id=context.quota_observation_id,
                intent_at=now,
                identity=context.identity,
            )
        try:
            if context.journal.get_process_use(parent.process_use_id) is not None:
                raise ValueError("process-use ID was already retained; replay is refused")
            retained = context.journal.create_process_use_intent(parent)
            readback = context.journal.get_process_use(parent.process_use_id)
            if retained.intent != parent or readback is None or readback.intent != parent:
                raise ValueError("process-use intent readback differs from the requested payload")
            decoded = decode_process_use_intent_v2(readback.intent.intent_payload, parent, capsule)
            if decoded != typed_intent or readback.events:
                raise ValueError("retained process-use intent is not the exact unresolved intent")
            validate_process_use_intent_v2(decoded, readback.intent, capsule)
            if fake_composition_selected and offline_test_composition is not None:
                offline_test_composition.retain_launch_intent(decoded, readback.intent)
        except Exception as error:
            raise LaunchBoundaryUnavailableError(
                "process-use intent was not durably acknowledged; launch was refused"
            ) from error

        await manager_root.anchor.revalidate()
        before_unit = await _unit_observer(decoded, parent, capsule, manager_root.anchor)
        if not isinstance(before_unit, UnitAbsentObservation):
            raise LaunchBoundaryUnavailableError(
                "the exact process-use unit already exists; launch was refused"
            )
        await manager_root.anchor.revalidate()
        description = expected_unit_description(
            typed_intent.process_use_id, typed_intent.launch_token, typed_intent.capsule_digest
        )
        spawn_owns_callback = _spawn is _spawn_without_stop_authority
        if spawn_owns_callback:
            process = await _spawn(
                scope,
                argv,
                env,
                cwd,
                description,
                limit,
                _on_spawn=_on_spawn,
            )
        else:
            process = await _spawn(scope, argv, env, cwd, description, limit)
        try:
            if not spawn_owns_callback and _on_spawn is not None:
                _on_spawn(process)
            await manager_root.anchor.revalidate()
            unit = await _unit_observer(decoded, parent, capsule, manager_root.anchor)
            if not isinstance(unit, (UnitPresentActiveObservation, UnitPresentStoppedObservation)):
                raise ValueError("exact unit observation did not retain a concrete ControlGroup")
            observation = CodexObservedProcessUseV2.model_validate(
                {
                    "process_use_id": typed_intent.process_use_id,
                    "runtime_id": typed_intent.runtime_id,
                    "owner_generation": typed_intent.owner_generation,
                    "capsule_digest": typed_intent.capsule_digest,
                    "provider_id": typed_intent.provider_id,
                    "profile_id": typed_intent.profile_id,
                    "unit_name": typed_intent.unit_name,
                    "manager_namespace": typed_intent.manager_namespace,
                    "unit_description": unit.description,
                    "invocation_id": unit.invocation_id,
                    "control_group": unit.control_group,
                    "payload_version": 2,
                    "resolver_version": typed_intent.resolver_version,
                    "unit_slice": typed_intent.unit_slice,
                    "manager_control_group_root": typed_intent.manager_control_group_root,
                    "manager_control_group_root_identity": (
                        typed_intent.manager_control_group_root_identity
                    ),
                    "unit_component": typed_intent.unit_component,
                    "expected_control_group": typed_intent.expected_control_group,
                }
            )
            payload = encode_observed_process_use_v2(observation, parent, typed_intent, capsule)
            event = ProviderProcessUseEventInput(
                process_use_id=parent.process_use_id,
                sequence=1,
                event_kind="OBSERVED",
                event_payload=payload,
                recorded_at=datetime.now(UTC),
            )
            expected_event = ProviderProcessUseEvent(
                process_use_id=event.process_use_id,
                sequence=event.sequence,
                event_kind=event.event_kind,
                event_payload=event.event_payload,
                event_digest=hashlib.sha256(event.event_payload).hexdigest(),
                recorded_at=event.recorded_at,
            )
            stored = context.journal.append_process_use_event(event)
            if stored != expected_event:
                raise ValueError("OBSERVED append acknowledgement differs from its payload")
            readback = context.journal.get_process_use(parent.process_use_id)
            if (
                readback is None
                or readback.intent != parent
                or readback.intent_digest != hashlib.sha256(parent.intent_payload).hexdigest()
                or len(readback.events) != 1
            ):
                raise ValueError("OBSERVED process-use readback differs from the expected record")
            observed = readback.events[0]
            if observed != expected_event:
                raise ValueError("OBSERVED process-use readback differs from the expected event")
        except BaseException as error:
            await _kill_spawned_group(process, scope.settings.kill_wait)
            if isinstance(error, asyncio.CancelledError):
                raise
            raise LaunchBoundaryUnavailableError(
                "process-use observation remains unresolved after scope launch",
                contained=False,
            ) from error
        return process
