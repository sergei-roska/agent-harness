"""Private fixed offline composition for the installed Product child fixture."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import hashlib
import json
import os
import select
import signal
import stat
import sys
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agent_harness.core.developer_tools import DeveloperPolicyGrantReader, DeveloperToolPolicy
from agent_harness.providers.codex.cgroup_v2 import (
    CgroupSubtreePopulatedNonempty,
    CgroupV2ProfileScopeEntry,
    CgroupV2ProfileScopeInventory,
    CgroupV2SubtreeSnapshot,
)
from agent_harness.providers.codex.developer import DeveloperControlSettings
from agent_harness.providers.codex.launch import ScopeLaunch
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PinnedManagerAnchor,
    PrelaunchManagerRoot,
)
from agent_harness.providers.codex.process_use import (
    CgroupSubtreePopulatedEmpty,
    CodexProcessUseIntentV2,
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    PhysicalIdentity,
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.unit_stopper import UnitStopResult
from agent_harness.state.invocations import ProviderProcessUseIntent

_MANAGER_RELATIVE = "/user.slice/user-{uid}.slice/user@{uid}.service"
_WRAPPER_MARKER = "# agent-harness-fixed-offline-fake-v1\n"
_ProcessStatus = Literal["LIVE", "ABSENT"]
_LIBC = ctypes.CDLL(None, use_errno=True)
_LIBC.syscall.restype = ctypes.c_long
_SYS_PIDFD_SEND_SIGNAL = 424
_SYS_PIDFD_OPEN = 434


def prepare_fake_app_server(
    binary: Path,
    *,
    wait_for_cancel: bool = False,
    profile_switch_test: bool = False,
    quota_wait_test: bool = False,
    checkpoint_restart_test: bool = False,
    turn_start_ack_loss_test: bool = False,
    reviewer_approve_drain_test: bool = False,
) -> str:
    """Write one exact code-owned fake wrapper mode used by offline fixtures."""
    if not isinstance(binary, Path) or not binary.is_absolute():
        raise ValueError("fake AppServer destination must be an absolute path")
    if any(
        type(value) is not bool
        for value in (
            wait_for_cancel,
            profile_switch_test,
            quota_wait_test,
            checkpoint_restart_test,
            turn_start_ack_loss_test,
            reviewer_approve_drain_test,
        )
    ):
        raise ValueError("fake AppServer mode flags must be bool values")
    if (
        sum(
            (
                wait_for_cancel,
                profile_switch_test,
                quota_wait_test,
                checkpoint_restart_test,
                turn_start_ack_loss_test,
                reviewer_approve_drain_test,
            )
        )
        > 1
    ):
        raise ValueError("fake AppServer fixture modes cannot be combined")
    body = _wrapper_bytes(
        wait_for_cancel=wait_for_cancel,
        profile_switch_test=profile_switch_test,
        quota_wait_test=quota_wait_test,
        checkpoint_restart_test=checkpoint_restart_test,
        turn_start_ack_loss_test=turn_start_ack_loss_test,
        reviewer_approve_drain_test=reviewer_approve_drain_test,
    )
    binary.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(binary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        binary.unlink(missing_ok=True)
        raise
    return hashlib.sha256(body).hexdigest()


@dataclass(slots=True)
class ProductOfflineComposition:
    """The exact private fake-only OS and process ports used by the child fixture."""

    _fixed_identity: str = "PRODUCT_OFFLINE_FAKE_COMPOSITION_V1"
    _launch_intents: dict[str, tuple[CodexProcessUseIntentV2, ProviderProcessUseIntent]] | None = (
        None
    )
    _provider_runtime_digest: str | None = None
    _fake_binary_path: str | None = None
    _fake_binary_sha256: str | None = None
    _retained_processes: dict[int, asyncio.subprocess.Process] | None = None
    _developer_binding_root: Path | None = None
    _developer_policies: tuple[DeveloperToolPolicy, ...] = ()
    _developer_grant_reader: DeveloperPolicyGrantReader | None = None
    _use_product_resource_developer_controls: bool = False

    def __post_init__(self) -> None:
        if self._launch_intents is None:
            self._launch_intents = {}
        if self._retained_processes is None:
            self._retained_processes = {}
        if type(self._use_product_resource_developer_controls) is not bool:
            raise TypeError("resource-backed Developer opt-in must be a bool")
        if self._use_product_resource_developer_controls and (
            self._developer_binding_root is not None
            or self._developer_policies
            or self._developer_grant_reader is not None
        ):
            raise ValueError(
                "resource-backed Developer controls cannot mix explicit fixture inputs"
            )
        if not isinstance(self._developer_policies, tuple) or any(
            not isinstance(policy, DeveloperToolPolicy) for policy in self._developer_policies
        ):
            raise TypeError("offline Developer policies must be an immutable policy tuple")
        if self._developer_binding_root is not None and (
            not isinstance(self._developer_binding_root, Path)
            or not self._developer_binding_root.is_absolute()
        ):
            raise ValueError("offline Developer binding root must be an explicit absolute Path")
        if (self._developer_binding_root is None) != (not self._developer_policies):
            raise ValueError("offline Developer policy and binding root must be supplied together")
        if (self._developer_grant_reader is None) != (not self._developer_policies):
            raise ValueError("offline Developer policies require an explicit current grant reader")
        if self._developer_grant_reader is not None and not callable(
            getattr(self._developer_grant_reader, "current_policy_sha256", None)
        ):
            raise TypeError("offline Developer grant reader must expose current policy digests")

    def _developer_control_settings(
        self,
        catalog: Any,
        *,
        expected_binding_root_identity: tuple[int, int, int, int] | None = None,
    ) -> DeveloperControlSettings | None:
        """Build controls only from the explicit private offline fixture inputs."""
        if self._fixed_identity != "PRODUCT_OFFLINE_FAKE_COMPOSITION_V1":
            raise ValueError("offline composition identity changed")
        if self._use_product_resource_developer_controls:
            raise ValueError("resource-backed Developer controls require pinned Product resources")
        if not self._developer_policies:
            return None
        assert self._developer_binding_root is not None
        assert self._developer_grant_reader is not None
        return DeveloperControlSettings(
            catalog=catalog,
            binding_root=self._developer_binding_root,
            policies=self._developer_policies,
            grant_reader=self._developer_grant_reader,
            expected_binding_root_identity=expected_binding_root_identity,
        )

    def retain_launch_intent(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
    ) -> None:
        if self._fixed_identity != "PRODUCT_OFFLINE_FAKE_COMPOSITION_V1":
            raise ValueError("offline composition identity changed")
        if intent.launch_token in (self._launch_intents or {}):
            raise ValueError("offline launch token was already retained")
        assert self._launch_intents is not None
        self._launch_intents[intent.launch_token] = (intent, parent)

    def validate(self, resources: Any, binding: Any | None = None) -> None:
        if self._fixed_identity != "PRODUCT_OFFLINE_FAKE_COMPOSITION_V1":
            raise ValueError("offline composition identity changed")
        resources.validate()
        resources.revalidate_provider_runtime_configuration()
        observation = resources.provider_runtime_observation
        settings = observation.settings
        expected_digest = observation.digest if binding is None else binding.provider_runtime_digest
        if settings is None or observation.digest != expected_digest:
            raise ValueError("offline provider settings do not match the launch pin")
        self.validate_binary(settings.codex_binary)
        self._bind_pins(observation.digest, settings.codex_binary)

    def validate_service(self, service: Any, command: Any) -> None:
        if command.runtime_id != service._runtime_id:
            raise ValueError("offline composition Runtime identity changed")
        observation = service._provider_runtime_loader.load()
        if observation.settings is None or observation.digest is None:
            raise ValueError("offline composition requires pinned Codex settings")
        self.validate_binary(observation.settings.codex_binary)
        self._bind_pins(observation.digest, observation.settings.codex_binary)

    def validate_capsule(
        self,
        capsule: RecoveryCapsuleV2,
        *,
        stored_boot_id: str | None = None,
        current_boot_id: str | None = None,
    ) -> None:
        if type(capsule) is not RecoveryCapsuleV2:
            raise ValueError("offline composition requires an exact retained V2 capsule")
        codex = next((item for item in capsule.executables if item.name == "codex"), None)
        if codex is None:
            raise ValueError("offline capsule has no pinned fake AppServer")
        binary = Path(codex.identity.physical.path)
        if self._fake_binary_path is not None and str(binary) != self._fake_binary_path:
            raise ValueError("retained capsule fake executable path changed")
        self.validate_binary(binary)
        verify_capsule_physical_identities(
            capsule, stored_boot_id=stored_boot_id, current_boot_id=current_boot_id
        )

    def prepare_profile_inventory(self, capsule: RecoveryCapsuleV2, profile_id: str) -> None:
        """Create the empty fixture inventory only at the known pre-spawn launch boundary."""
        self.validate_capsule(capsule)
        profile_root = _profile_root(capsule, profile_id)
        directory = profile_root / ".offline-process-use"
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            _validate_state_directory(directory)
        except OSError:
            raise RuntimeError("fake process inventory could not be initialized") from None
        else:
            _fsync_directory(profile_root)

    def _bind_pins(self, provider_digest: str, binary: Path) -> None:
        content = _read_fake_wrapper(binary)
        content_digest = hashlib.sha256(content).hexdigest()
        if self._provider_runtime_digest not in (None, provider_digest):
            raise ValueError("offline provider-runtime digest changed")
        if self._fake_binary_path not in (None, str(binary)):
            raise ValueError("offline fake executable path changed")
        if self._fake_binary_sha256 not in (None, content_digest):
            raise ValueError("offline fake executable content pin changed")
        self._provider_runtime_digest = provider_digest
        self._fake_binary_path = str(binary)
        self._fake_binary_sha256 = content_digest

    @staticmethod
    def validate_binary(binary: Path) -> None:
        _read_fake_wrapper(binary)

    @asynccontextmanager
    async def capture_manager(
        self, capsule: RecoveryCapsuleV2
    ) -> AsyncIterator[PrelaunchManagerRoot]:
        verify_capsule_physical_identities(capsule)
        root, identity = _manager_identity(capsule)
        snapshot = _snapshot(capsule, root, identity)

        async def revalidate() -> ManagerAnchorSnapshot:
            return snapshot.model_copy(update={"observed_at": datetime.now(UTC)})

        anchor = PinnedManagerAnchor(
            before=snapshot,
            _capsule_digest=capsule_sha256(capsule),
            _revalidator=revalidate,
            _held_fds=(),
        )
        try:
            yield PrelaunchManagerRoot(root, identity, anchor)
            await anchor.revalidate()
        finally:
            if not anchor._closed:
                anchor._close()

    @asynccontextmanager
    async def open_manager_anchor(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        capsule: RecoveryCapsuleV2,
    ) -> AsyncIterator[PinnedManagerAnchor]:
        checked = validate_process_use_intent(intent, parent, capsule)
        root, identity = _manager_identity(capsule)
        if (
            checked.manager_control_group_root != root
            or checked.manager_control_group_root_identity != identity
        ):
            raise ValueError("fake manager anchor identity differs from retained intent")
        snapshot = _snapshot(capsule, root, identity)

        async def revalidate() -> ManagerAnchorSnapshot:
            return snapshot.model_copy(update={"observed_at": datetime.now(UTC)})

        async def stop(unit_name: str) -> None:
            if unit_name != checked.unit_name:
                raise ValueError("fake stop unit differs from retained intent")
            await self._stop_process(checked, capsule)

        anchor = PinnedManagerAnchor(
            before=snapshot,
            _capsule_digest=capsule_sha256(capsule),
            _revalidator=revalidate,
            _held_fds=(),
            _stop_callback=stop,
            _stop_unit_name=checked.unit_name,
        )
        try:
            await anchor.revalidate()
            yield anchor
            if not anchor._closed:
                await anchor.revalidate()
        except BaseException:
            raise
        finally:
            anchor._close()

    async def observe_exact_unit(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        capsule: RecoveryCapsuleV2,
        anchor: PinnedManagerAnchor,
    ) -> Any:
        checked = validate_process_use_intent(intent, parent, capsule)
        self._validate_anchor(checked, capsule, anchor)
        record = self._read_record(checked, capsule)
        now = datetime.now(UTC)
        if record is None:
            launch = (
                None
                if self._launch_intents is None
                else self._launch_intents.get(checked.launch_token)
            )
            if launch is None or launch != (intent, parent):
                raise RuntimeError("fake process state is missing; unit absence is unknown")
            directory = self._state_path(checked, capsule).parent
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if any(
                state == "LIVE" for _row, state in self._profile_rows(capsule, checked.profile_id)
            ):
                raise RuntimeError("fake process state is unknown before launch")
            await anchor.revalidate()
            return UnitAbsentObservation(
                status="ABSENT",
                unit_name=checked.unit_name,
                load_state="not-found",
                observed_at=now,
            )
        pid = record["pid"]
        invocation = record["invocation_id"]
        if _process_status(pid, record["start_time_ticks"]) == "LIVE":
            await anchor.revalidate()
            return UnitPresentActiveObservation(
                status="PRESENT_ACTIVE",
                unit_id=checked.unit_name,
                unit_name=checked.unit_name,
                description=record["description"],
                slice="codex.slice",
                invocation_id=invocation,
                load_state="loaded",
                active_state="active",
                sub_state="running",
                job_id=0,
                job_path="/",
                control_group=checked.expected_control_group,
                observed_at=now,
            )
        await anchor.revalidate()
        return UnitPresentStoppedObservation(
            status="PRESENT_STOPPED",
            unit_id=checked.unit_name,
            unit_name=checked.unit_name,
            description=record["description"],
            slice="codex.slice",
            invocation_id=invocation,
            load_state="loaded",
            active_state="inactive",
            sub_state="dead",
            job_id=0,
            job_path="/",
            control_group=checked.expected_control_group,
            observed_at=now,
        )

    async def stop_exact_unit(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        capsule: RecoveryCapsuleV2,
        anchor: PinnedManagerAnchor,
        _guard: object,
        _previous: object,
    ) -> UnitStopResult:
        checked = validate_process_use_intent(intent, parent, capsule)
        self._validate_anchor(checked, capsule, anchor)
        await anchor._stop_exact_unit(checked.unit_name)
        await anchor.revalidate()
        record = self._read_record(checked, capsule)
        if record is None:
            raise RuntimeError("fake process state is missing after exact-unit stop")
        if _process_status(record["pid"], record["start_time_ticks"]) == "LIVE":
            raise RuntimeError("fake AppServer did not stop")
        return UnitStopResult(status="COMMAND_COMPLETED", unit_name=checked.unit_name)

    def observe_subtree(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        capsule: RecoveryCapsuleV2,
    ) -> CgroupV2SubtreeSnapshot:
        checked = validate_process_use_intent(intent, parent, capsule)
        now = datetime.now(UTC)
        live = self._read_record(checked, capsule)
        if live is None:
            raise RuntimeError("fake process state is unknown for retained process-use intent")
        rows = self._profile_rows(capsule, checked.profile_id)
        if not any(row["unit_name"] == checked.unit_name for row, _state in rows):
            raise RuntimeError("retained process-use unit is absent from profile inventory")
        if any(
            state == "LIVE" and row["capsule_digest"] != capsule_sha256(capsule)
            for row, state in rows
        ):
            raise RuntimeError("active fixture process belongs to another capsule")
        nonempty = any(state == "LIVE" for _row, state in rows)
        observation = (
            CgroupSubtreePopulatedNonempty(
                status="POPULATED_NONEMPTY",
                control_group=checked.expected_control_group,
                populated=1,
            )
            if nonempty
            else CgroupSubtreePopulatedEmpty(
                status="POPULATED", control_group=checked.expected_control_group, populated=0
            )
        )
        return CgroupV2SubtreeSnapshot(
            observation=observation,
            cgroup2_mount_id=1,
            cgroup2_mount_point_identity=capsule.cgroup_root,
            started_at=now,
            completed_at=now,
        )

    def observe_profile_inventory(
        self,
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        capsule: RecoveryCapsuleV2,
    ) -> CgroupV2ProfileScopeInventory:
        checked = validate_process_use_intent(intent, parent, capsule)
        now = datetime.now(UTC)
        record = self._read_record(checked, capsule)
        if record is None:
            raise RuntimeError("fake process state is missing from profile inventory")
        codex_identity = _physical_directory(
            capsule, f"{checked.manager_control_group_root}/codex.slice", 2
        )
        entries_list: list[CgroupV2ProfileScopeEntry] = []
        for row, state in self._profile_rows(capsule, checked.profile_id):
            if state == "LIVE":
                if row["capsule_digest"] != capsule_sha256(capsule):
                    raise RuntimeError("active fixture process belongs to another capsule")
                entries_list.append(
                    CgroupV2ProfileScopeEntry(
                        unit_name=row["unit_name"],
                        identity=_physical_directory(
                            capsule,
                            f"{codex_identity.path}/{row['unit_name']}",
                            3 + _unit_inode_delta(row["unit_name"]),
                        ),
                    )
                )
        entries = tuple(sorted(entries_list, key=lambda item: item.unit_name))
        return CgroupV2ProfileScopeInventory(
            profile_id=checked.profile_id,
            entries=entries,
            codex_slice_identity=codex_identity,
            cgroup2_mount_id=1,
            cgroup2_mount_point_identity=capsule.cgroup_root,
            started_at=now,
            completed_at=now,
        )

    def _profile_rows(
        self, capsule: RecoveryCapsuleV2, profile_id: str
    ) -> tuple[tuple[dict[str, Any], _ProcessStatus], ...]:
        directory = _profile_root(capsule, profile_id) / ".offline-process-use"
        _validate_state_directory(directory)
        try:
            paths = tuple(directory.iterdir())
        except OSError:
            raise RuntimeError("fake profile process inventory is unknown") from None
        rows: list[tuple[dict[str, Any], _ProcessStatus]] = []
        for path in paths:
            if path.suffix != ".json":
                raise RuntimeError("fake profile process inventory has an unknown entry")
            try:
                row = _read_state_json(path)
                _validate_inventory_record(row, profile_id, path.stem, capsule.runtime_id)
                state = _process_status(row["pid"], row["start_time_ticks"])
            except (OSError, KeyError, ValueError, TypeError, RuntimeError):
                raise RuntimeError(
                    "fake profile process inventory is malformed or unknown"
                ) from None
            rows.append((row, state))
        return tuple(rows)

    async def observe_profile_units(
        self, settings: Any, profile_id: str, capsule: RecoveryCapsuleV2
    ) -> tuple[str, ...]:
        del settings
        units = [
            row["unit_name"]
            for row, state in self._profile_rows(capsule, profile_id)
            if state == "LIVE"
        ]
        return tuple(sorted(units))

    async def spawn_fake_app_server(
        self,
        scope: ScopeLaunch,
        argv: Sequence[str],
        env: Mapping[str, str],
        cwd: str,
        _description: str,
        limit: int,
    ) -> asyncio.subprocess.Process:
        context = scope.process_use_context
        if context is None:
            raise ValueError("fake AppServer spawn requires journaled process-use context")
        if not self._launch_intents or context.identity.launch_token not in self._launch_intents:
            raise ValueError("fake spawn has no retained intent for its launch token")
        intent, parent = self._launch_intents.pop(context.identity.launch_token)
        checked = validate_process_use_intent(intent, parent, context.capsule)
        codex = next(
            (entry for entry in context.capsule.executables if entry.name == "codex"), None
        )
        if codex is None or not argv or argv[0] != codex.identity.physical.path:
            raise ValueError("fake spawn executable differs from retained capsule")
        _read_fake_wrapper(Path(argv[0]))
        verify_capsule_physical_identities(context.capsule)
        state_path = self._state_path(checked, context.capsule)
        state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        reservation = {
            "status": "SPAWNING",
            "unit_name": checked.unit_name,
            "process_use_id": checked.process_use_id,
            "launch_token": checked.launch_token,
            "profile_id": checked.profile_id,
            "runtime_id": checked.runtime_id,
            "owner_generation": checked.owner_generation,
            "description": _description,
            "control_group": checked.expected_control_group,
            "capsule_digest": capsule_sha256(context.capsule),
        }
        _write_state_record(state_path, reservation, exclusive=True)
        spawn = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=dict(env),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                pass_fds=(scope.lock.fd,),
                limit=limit,
            ),
            name="offline-fake-app-server-spawn",
        )
        cancelled = False
        while not spawn.done():
            try:
                await asyncio.shield(spawn)
            except asyncio.CancelledError:
                cancelled = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
        try:
            process = spawn.result()
        except BaseException:
            if not cancelled:
                state_path.unlink(missing_ok=True)
                _fsync_directory(state_path.parent)
            raise
        assert self._retained_processes is not None
        self._retained_processes[process.pid] = process
        if cancelled:
            await self._settle_failed_spawn(process, state_path, None)
            raise asyncio.CancelledError
        start_time_ticks: int | None = None
        try:
            start_time_ticks = _process_start_time(process.pid)
            record = {
                "status": "RUNNING",
                "unit_name": checked.unit_name,
                "process_use_id": checked.process_use_id,
                "launch_token": checked.launch_token,
                "profile_id": checked.profile_id,
                "runtime_id": checked.runtime_id,
                "owner_generation": checked.owner_generation,
                "pid": process.pid,
                "start_time_ticks": start_time_ticks,
                "invocation_id": hashlib.sha256(
                    f"{checked.process_use_id}:{process.pid}".encode("ascii")
                ).hexdigest()[:32],
                "description": _description,
                "control_group": checked.expected_control_group,
                "capsule_digest": capsule_sha256(context.capsule),
            }
            _write_state_record(state_path, record)
        except BaseException:
            await self._settle_failed_spawn(process, state_path, start_time_ticks)
            raise
        del self._retained_processes[process.pid]
        return process

    async def _settle_failed_spawn(
        self, process: asyncio.subprocess.Process, path: Path, start_time_ticks: int | None
    ) -> None:
        """Retain, stop, join, and drain a child whose launch state could not be committed."""
        if self._retained_processes is None:
            raise RuntimeError("fake child retention state is missing")
        cleanup = asyncio.create_task(
            _settle_spawned_process(process, start_time_ticks),
            name="offline-fake-app-server-failure-cleanup",
        )
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
        cleanup.result()
        self._retained_processes.pop(process.pid, None)
        path.unlink(missing_ok=True)
        _fsync_directory(path.parent)
        if cancelled:
            raise asyncio.CancelledError

    def validate_process_use(
        self,
        scope: ScopeLaunch,
        argv: Sequence[str],
        env: Mapping[str, str],
        cwd: str,
    ) -> None:
        context = scope.process_use_context
        if context is None:
            raise ValueError("offline fake process-use launch has no context")
        capsule = context.capsule
        codex = next((entry for entry in capsule.executables if entry.name == "codex"), None)
        if codex is None or not argv or argv[0] != codex.identity.physical.path:
            raise ValueError("offline fake AppServer differs from retained capsule")
        binary = Path(argv[0])
        _read_fake_wrapper(binary)
        if env.get("HOME") != cwd or not cwd.startswith(str(binary.parent.parent)):
            raise ValueError("offline AppServer profile environment is outside fixture")

    def _validate_anchor(
        self,
        intent: CodexProcessUseIntentV2,
        capsule: RecoveryCapsuleV2,
        anchor: PinnedManagerAnchor,
    ) -> None:
        root, identity = _manager_identity(capsule)
        if (
            type(anchor) is not PinnedManagerAnchor
            or anchor.capsule_digest != capsule_sha256(capsule)
            or intent.manager_control_group_root != root
            or intent.manager_control_group_root_identity != identity
            or anchor.before.manager_control_group != root
            or anchor.before.manager_control_group_root_identity != identity
        ):
            raise ValueError("offline manager anchor identity changed")

    def _state_path(self, intent: CodexProcessUseIntentV2, capsule: RecoveryCapsuleV2) -> Path:
        profile = _profile_root(capsule, intent.profile_id)
        return profile / ".offline-process-use" / f"{intent.unit_name}.json"

    def _read_record(
        self, intent: CodexProcessUseIntentV2, capsule: RecoveryCapsuleV2
    ) -> dict[str, Any] | None:
        path = self._state_path(intent, capsule)
        try:
            path.lstat()
        except FileNotFoundError:
            return None
        except OSError:
            raise RuntimeError("fake process state is unknown") from None
        try:
            value = _read_state_json(path)
        except (OSError, ValueError, TypeError):
            raise RuntimeError("fake process state is malformed") from None
        if type(value) is not dict:
            raise RuntimeError("fake process state differs from retained identity")
        pid = value.get("pid")
        start_time_ticks = value.get("start_time_ticks")
        if (
            type(pid) is not int
            or pid <= 0
            or type(start_time_ticks) is not int
            or start_time_ticks <= 0
        ):
            raise RuntimeError("fake process identity is malformed")
        if (
            value.get("status") != "RUNNING"
            or value.get("unit_name") != intent.unit_name
            or value.get("process_use_id") != intent.process_use_id
            or value.get("launch_token") != intent.launch_token
            or value.get("profile_id") != intent.profile_id
            or value.get("runtime_id") != intent.runtime_id
            or value.get("owner_generation") != intent.owner_generation
            or value.get("control_group") != intent.expected_control_group
            or value.get("capsule_digest") != capsule_sha256(capsule)
            or type(value.get("invocation_id")) is not str
            or value.get("invocation_id")
            != hashlib.sha256(f"{intent.process_use_id}:{pid}".encode("ascii")).hexdigest()[:32]
        ):
            raise RuntimeError("fake process state differs from retained identity")
        return value

    async def _stop_process(
        self, intent: CodexProcessUseIntentV2, capsule: RecoveryCapsuleV2
    ) -> None:
        record = self._read_record(intent, capsule)
        if record is None:
            raise RuntimeError("fake process-use state is missing and cannot prove absence")
        state = _process_status(record["pid"], record["start_time_ticks"])
        if state == "ABSENT":
            return
        _signal_exact_process(record["pid"], record["start_time_ticks"], signal.SIGTERM)
        deadline = time.monotonic() + 2.0
        state = _process_status(record["pid"], record["start_time_ticks"])
        while state == "LIVE" and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
            state = _process_status(record["pid"], record["start_time_ticks"])
        if state == "LIVE":
            raise RuntimeError("fake AppServer stop did not settle")


def _wrapper_bytes(
    *,
    wait_for_cancel: bool = False,
    profile_switch_test: bool = False,
    quota_wait_test: bool = False,
    checkpoint_restart_test: bool = False,
    turn_start_ack_loss_test: bool = False,
    reviewer_approve_drain_test: bool = False,
) -> bytes:
    if wait_for_cancel:
        mode_argument = " --offline-cancel-test"
    elif profile_switch_test:
        mode_argument = " --offline-profile-switch-test"
    elif quota_wait_test:
        mode_argument = " --offline-quota-wait-test"
    elif checkpoint_restart_test:
        mode_argument = " --offline-checkpoint-restart-test"
    elif turn_start_ack_loss_test:
        mode_argument = " --offline-turn-start-ack-loss-test"
    elif reviewer_approve_drain_test:
        mode_argument = " --offline-reviewer-approve-drain-test"
    else:
        mode_argument = ""
    return (
        "#!/bin/sh\n"
        + _WRAPPER_MARKER
        + f"exec {sys.executable!r} -I -m agent_harness.runtime.product_fake_app_server"
        + mode_argument
        + ' "$@"\n'
    ).encode("ascii")


def _read_fake_wrapper(binary: Path) -> bytes:
    if not isinstance(binary, Path) or not binary.is_absolute():
        raise ValueError("configured fake AppServer path is invalid")
    descriptor = os.open(
        binary,
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0),
    )
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or (info.st_uid, stat.S_IMODE(info.st_mode)) != (
            os.getuid(),
            0o700,
        ):
            raise ValueError("configured Codex executable is not the fixed fake AppServer")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            body = stream.read(1025)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if body not in (
        _wrapper_bytes(),
        _wrapper_bytes(wait_for_cancel=True),
        _wrapper_bytes(profile_switch_test=True),
        _wrapper_bytes(quota_wait_test=True),
        _wrapper_bytes(checkpoint_restart_test=True),
        _wrapper_bytes(turn_start_ack_loss_test=True),
        _wrapper_bytes(reviewer_approve_drain_test=True),
    ):
        raise ValueError("configured Codex executable is not the fixed fake AppServer")
    return body


def _manager_identity(capsule: RecoveryCapsuleV2) -> tuple[str, PhysicalIdentity]:
    root = _MANAGER_RELATIVE.format(uid=capsule.runtime_uid)
    base = capsule.cgroup_root
    identity = PhysicalIdentity(
        path=f"{base.path.rstrip('/')}{root}",
        kind="directory",
        device=base.device,
        inode=base.inode + 1,
        owner_uid=base.owner_uid,
        mode=base.mode,
    )
    return root, identity


def _snapshot(
    capsule: RecoveryCapsuleV2, root: str, identity: PhysicalIdentity
) -> ManagerAnchorSnapshot:
    from agent_harness.providers.codex.process_use import (
        INITIAL_CGROUP_NAMESPACE_INODE,
        NamespaceDeviceInode,
    )

    namespace = NamespaceDeviceInode(device=4, inode=INITIAL_CGROUP_NAMESPACE_INODE)
    mount_namespace = NamespaceDeviceInode(device=4, inode=4026531840)
    return ManagerAnchorSnapshot(
        manager_control_group=root,
        user_service_control_group=root,
        user_manager_init_scope_control_group=f"{root}/init.scope",
        user_service_unit_name=f"user@{capsule.runtime_uid}.service",
        user_service_main_pid=os.getpid(),
        main_pid_start_time=1,
        proc_main_pid_cgroup=f"{root}/init.scope",
        observer_cgroup_namespace=namespace,
        observer_mount_namespace=mount_namespace,
        manager_control_group_root_identity=identity,
        cgroup2_mount_id=1,
        cgroup2_mount_point=capsule.cgroup_root.path,
        mount_id_set_sha256="0" * 64,
        mount_count=1,
        mountinfo_attempts=1,
        observed_at=datetime.now(UTC),
    )


def _profile_root(capsule: RecoveryCapsuleV2, profile_id: str) -> Path:
    profile = next((item for item in capsule.profiles if item.profile_id == profile_id), None)
    if profile is None:
        raise ValueError("offline process-use profile is absent from capsule")
    return Path(profile.lock.path).parent


def _physical_directory(
    capsule: RecoveryCapsuleV2, path: str, inode_delta: int
) -> PhysicalIdentity:
    base = capsule.cgroup_root
    return PhysicalIdentity(
        path=path,
        kind="directory",
        device=base.device,
        inode=base.inode + inode_delta,
        owner_uid=base.owner_uid,
        mode=base.mode,
    )


def _unit_inode_delta(unit_name: str) -> int:
    return int(hashlib.sha256(unit_name.encode("ascii")).hexdigest()[:8], 16) + 1


def _process_status(pid: int, expected_start_time: int) -> _ProcessStatus:
    if type(pid) is not int or pid <= 0 or type(expected_start_time) is not int:
        raise RuntimeError("fake process PID or start identity is malformed")
    if expected_start_time <= 0:
        raise RuntimeError("fake process start identity is malformed")
    pidfd = _open_pidfd(pid)
    if pidfd is None:
        return "ABSENT"
    try:
        try:
            start_time, state = _read_proc_identity(pid)
        except FileNotFoundError:
            if _pidfd_exited(pidfd):
                return "ABSENT"
            raise RuntimeError("fake process observation is unknown") from None
        if start_time != expected_start_time or state in ("Z", "X"):
            return "ABSENT"
        return "LIVE"
    finally:
        os.close(pidfd)


def _open_pidfd(pid: int) -> int | None:
    if type(pid) is not int or pid <= 0:
        raise RuntimeError("fake process PID must be positive")
    opener = getattr(os, "pidfd_open", None)
    try:
        if callable(opener):
            return int(opener(pid, 0))
        if not sys.platform.startswith("linux"):
            raise RuntimeError("exact fake process observation requires Linux pidfd support")
        result = _LIBC.syscall(_SYS_PIDFD_OPEN, pid, 0)
        if result >= 0:
            return int(result)
        error_number = ctypes.get_errno()
        if error_number == errno.ESRCH:
            return None
        raise OSError(error_number, os.strerror(error_number))
    except ProcessLookupError:
        return None
    except OSError:
        raise RuntimeError("fake process observation is unknown") from None


def _read_proc_identity(pid: int) -> tuple[int, str]:
    if type(pid) is not int or pid <= 0:
        raise RuntimeError("fake process PID must be positive")
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except FileNotFoundError:
        raise
    except OSError:
        raise RuntimeError("fake process observation is unknown") from None
    separator = text.rfind(")")
    if separator < 0:
        raise RuntimeError("fake process observation is malformed")
    fields = text[separator + 2 :].split()
    if len(fields) <= 19 or len(fields[0]) != 1:
        raise RuntimeError("fake process observation is malformed")
    try:
        start_time = int(fields[19], 10)
    except ValueError:
        raise RuntimeError("fake process start identity is malformed") from None
    if start_time <= 0:
        raise RuntimeError("fake process start identity is malformed")
    return start_time, fields[0]


def _process_start_time(pid: int) -> int:
    start_time, _state = _read_proc_identity(pid)
    return start_time


def _pidfd_exited(pidfd: int) -> bool:
    poller = select.poll()
    poller.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
    return bool(poller.poll(0))


def _signal_exact_process(pid: int, start_time_ticks: int, requested_signal: int) -> None:
    if (
        type(pid) is not int
        or pid <= 0
        or type(start_time_ticks) is not int
        or start_time_ticks <= 0
    ):
        raise RuntimeError("fake process PID or start identity is malformed")
    pidfd = _open_pidfd(pid)
    if pidfd is None:
        return
    try:
        actual_start_time, _state = _read_proc_identity(pid)
        if actual_start_time != start_time_ticks or _pidfd_exited(pidfd):
            return
        try:
            sender = getattr(signal, "pidfd_send_signal", None)
            if callable(sender):
                sender(pidfd, requested_signal, None, 0)
            elif sys.platform.startswith("linux"):
                result = _LIBC.syscall(
                    _SYS_PIDFD_SEND_SIGNAL, pidfd, requested_signal, ctypes.c_void_p(), 0
                )
                if result < 0:
                    error_number = ctypes.get_errno()
                    raise OSError(error_number, os.strerror(error_number))
            else:
                raise RuntimeError("exact fake process stop requires Linux pidfd support")
        except ProcessLookupError:
            return
        except OSError:
            raise RuntimeError("fake process stop observation is unknown") from None
    finally:
        os.close(pidfd)


def _validate_inventory_record(row: Any, profile_id: str, stem: str, runtime_id: str) -> None:
    if type(row) is not dict or row.get("status") != "RUNNING":
        raise RuntimeError("fake process inventory row is not a complete running record")
    for key in ("unit_name", "process_use_id", "launch_token", "runtime_id"):
        value = row.get(key)
        if (
            type(value) is not str
            or not value
            or any(
                char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
                for char in value
            )
        ):
            raise RuntimeError("fake process inventory identity is malformed")
    if (
        row["unit_name"] != stem
        or row.get("profile_id") != profile_id
        or row.get("runtime_id") != runtime_id
        or type(row.get("owner_generation")) is not int
        or row["owner_generation"] <= 0
        or type(row.get("pid")) is not int
        or row["pid"] <= 0
        or type(row.get("start_time_ticks")) is not int
        or row["start_time_ticks"] <= 0
        or type(row.get("description")) is not str
        or type(row.get("control_group")) is not str
        or not row["control_group"].startswith("/")
        or type(row.get("capsule_digest")) is not str
        or len(row["capsule_digest"]) != 64
        or any(char not in "0123456789abcdef" for char in row["capsule_digest"])
        or row.get("invocation_id")
        != hashlib.sha256(
            f"{row.get('process_use_id')}:{row.get('pid')}".encode("ascii")
        ).hexdigest()[:32]
    ):
        raise RuntimeError("fake process inventory row differs from fixture identity")


def _write_state_record(path: Path, value: dict[str, Any], *, exclusive: bool = False) -> None:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    if exclusive:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            descriptor = os.open(path, flags, 0o600)
        except OSError:
            raise RuntimeError("offline process-use reservation could not be created") from None
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    else:
        temporary = path.with_name(path.name + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    _fsync_directory(path.parent)


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


async def _settle_spawned_process(
    process: asyncio.subprocess.Process, expected_start_time: int | None = None
) -> None:
    if process.pid <= 0:
        raise RuntimeError("spawned fake AppServer has an invalid PID")
    if process.returncode is None:
        if expected_start_time is None:
            try:
                expected_start_time = _process_start_time(process.pid)
            except (OSError, RuntimeError):
                expected_start_time = None
        if expected_start_time is not None:
            _signal_exact_process(process.pid, expected_start_time, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=2.0)
    except TimeoutError:
        if expected_start_time is None:
            raise RuntimeError("failed fake AppServer identity is unknown") from None
        _signal_exact_process(process.pid, expected_start_time, signal.SIGKILL)
        try:
            await asyncio.wait_for(process.wait(), timeout=2.0)
        except TimeoutError:
            raise RuntimeError("failed fake AppServer remains unresolved") from None
    if process.returncode is None:
        raise RuntimeError("fake AppServer exit was not confirmed")
    for stream in (process.stdout, process.stderr):
        if stream is None:
            raise RuntimeError("failed fake AppServer lost an output pipe")
        try:
            await asyncio.wait_for(stream.read(), timeout=2.0)
        except TimeoutError:
            raise RuntimeError("fake AppServer output EOF was not confirmed") from None


__all__ = ["ProductOfflineComposition", "prepare_fake_app_server"]


def _validate_state_directory(directory: Path) -> None:
    try:
        info = directory.stat(follow_symlinks=False)
    except OSError:
        raise RuntimeError("fake process inventory directory is unknown") from None
    if (
        directory.is_symlink()
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise RuntimeError("fake process inventory directory identity changed")


def _read_state_json(path: Path) -> Any:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise RuntimeError("fake process state entry is unknown") from None
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise RuntimeError("fake process state file identity changed")
        with os.fdopen(descriptor, "r", encoding="ascii") as stream:
            descriptor = -1
            return json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise RuntimeError("fake process state is malformed") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
