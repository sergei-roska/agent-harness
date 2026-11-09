"""Private fixed offline composition for the installed Product child fixture."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import stat
import sys
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.providers.codex.cgroup_v2 import (
    CgroupSubtreePopulatedNonempty,
    CgroupV2ProfileScopeEntry,
    CgroupV2ProfileScopeInventory,
    CgroupV2SubtreeSnapshot,
)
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


def prepare_fake_app_server(binary: Path) -> str:
    """Write the one code-owned executable shim used by offline fixtures."""
    if not isinstance(binary, Path) or not binary.is_absolute():
        raise ValueError("fake AppServer destination must be an absolute path")
    body = (
        "#!/bin/sh\n"
        + _WRAPPER_MARKER
        + f'exec {sys.executable!r} -I -m agent_harness.runtime.product_fake_app_server "$@"\n'
    ).encode("ascii")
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

    def __post_init__(self) -> None:
        if self._launch_intents is None:
            self._launch_intents = {}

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
        self._bind_pins(observation.digest, settings.codex_binary)

    def validate_service(self, service: Any, command: Any) -> None:
        if command.runtime_id != service._runtime_id:
            raise ValueError("offline composition Runtime identity changed")
        observation = service._provider_runtime_loader.load()
        if observation.settings is None or observation.digest is None:
            raise ValueError("offline composition requires pinned Codex settings")
        self._bind_pins(observation.digest, observation.settings.codex_binary)

    def validate_capsule(self, capsule: RecoveryCapsuleV2) -> None:
        if type(capsule) is not RecoveryCapsuleV2:
            raise ValueError("offline composition requires an exact retained V2 capsule")
        codex = next((item for item in capsule.executables if item.name == "codex"), None)
        if codex is None:
            raise ValueError("offline capsule has no pinned fake AppServer")
        binary = Path(codex.identity.physical.path)
        if self._fake_binary_path is not None and str(binary) != self._fake_binary_path:
            raise ValueError("retained capsule fake executable path changed")
        self.validate_binary(binary)
        verify_capsule_physical_identities(capsule)

    def _bind_pins(self, provider_digest: str, binary: Path) -> None:
        content_digest = hashlib.sha256(_wrapper_bytes()).hexdigest()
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
        body = _wrapper_bytes()
        info = binary.stat(follow_symlinks=False)
        if (
            binary.is_symlink()
            or not stat.S_ISREG(info.st_mode)
            or (info.st_uid, stat.S_IMODE(info.st_mode)) != (os.getuid(), 0o700)
            or binary.read_bytes() != body
            or hashlib.sha256(binary.read_bytes()).hexdigest() != hashlib.sha256(body).hexdigest()
        ):
            raise ValueError("configured Codex executable is not the fixed fake AppServer")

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
            await anchor.revalidate()
            anchor.close_after_revalidation()
        finally:
            if not anchor._closed and anchor._close_ready:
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
            await anchor.revalidate()
            return UnitAbsentObservation(
                status="ABSENT",
                unit_name=checked.unit_name,
                load_state="not-found",
                observed_at=now,
            )
        pid = record["pid"]
        invocation = record["invocation_id"]
        if _pid_is_live(pid):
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
        if record is not None and _pid_is_live(record["pid"]):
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
        nonempty = live is not None and _pid_is_live(live["pid"])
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
        entries: tuple[CgroupV2ProfileScopeEntry, ...] = ()
        codex_identity = None
        if record is not None and _pid_is_live(record["pid"]):
            codex_identity = _physical_directory(
                capsule, f"{checked.manager_control_group_root}/codex.slice", 2
            )
            entries = (
                CgroupV2ProfileScopeEntry(
                    unit_name=checked.unit_name,
                    identity=_physical_directory(
                        capsule, f"{codex_identity.path}/{checked.unit_name}", 3
                    ),
                ),
            )
        return CgroupV2ProfileScopeInventory(
            profile_id=checked.profile_id,
            entries=entries,
            codex_slice_identity=codex_identity,
            cgroup2_mount_id=1,
            cgroup2_mount_point_identity=capsule.cgroup_root,
            started_at=now,
            completed_at=now,
        )

    async def observe_profile_units(
        self, settings: Any, profile_id: str, capsule: RecoveryCapsuleV2
    ) -> tuple[str, ...]:
        del settings
        root = _profile_root(capsule, profile_id)
        directory = root / ".offline-process-use"
        if not directory.exists():
            return ()
        units = []
        for path in directory.glob("*.json"):
            try:
                row = json.loads(path.read_text(encoding="ascii"))
                if _pid_is_live(row["pid"]):
                    units.append(row["unit_name"])
            except (OSError, KeyError, ValueError, TypeError):
                raise RuntimeError("fake process inventory is malformed") from None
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
        if (
            codex is None
            or not argv
            or argv[0] != codex.identity.physical.path
            or Path(argv[0]).read_bytes() != _wrapper_bytes()
        ):
            raise ValueError("fake spawn executable differs from retained capsule")
        verify_capsule_physical_identities(context.capsule)
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=dict(env),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            pass_fds=(scope.lock.fd,),
            limit=limit,
        )
        state_path = self._state_path(checked, context.capsule)
        state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = {
            "unit_name": checked.unit_name,
            "process_use_id": checked.process_use_id,
            "launch_token": checked.launch_token,
            "profile_id": checked.profile_id,
            "runtime_id": checked.runtime_id,
            "owner_generation": checked.owner_generation,
            "pid": process.pid,
            "invocation_id": hashlib.sha256(
                f"{checked.process_use_id}:{process.pid}".encode("ascii")
            ).hexdigest()[:32],
            "description": _description,
            "control_group": checked.expected_control_group,
            "capsule_digest": capsule_sha256(context.capsule),
        }
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, sort_keys=True), encoding="ascii")
        os.chmod(temporary, 0o600)
        os.replace(temporary, state_path)
        descriptor = os.open(state_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return process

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
        if binary.read_bytes() != _wrapper_bytes():
            raise ValueError("offline fake AppServer content identity changed")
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
            value = json.loads(path.read_text(encoding="ascii"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError):
            raise RuntimeError("fake process state is malformed") from None
        if (
            type(value) is not dict
            or value.get("unit_name") != intent.unit_name
            or value.get("process_use_id") != intent.process_use_id
            or value.get("launch_token") != intent.launch_token
            or value.get("profile_id") != intent.profile_id
            or value.get("runtime_id") != intent.runtime_id
            or value.get("owner_generation") != intent.owner_generation
            or value.get("control_group") != intent.expected_control_group
            or value.get("capsule_digest") != capsule_sha256(capsule)
            or type(value.get("pid")) is not int
            or type(value.get("invocation_id")) is not str
        ):
            raise RuntimeError("fake process state differs from retained identity")
        return value

    async def _stop_process(
        self, intent: CodexProcessUseIntentV2, capsule: RecoveryCapsuleV2
    ) -> None:
        record = self._read_record(intent, capsule)
        if record is None or not _pid_is_live(record["pid"]):
            return
        try:
            os.kill(record["pid"], signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + 2.0
        while _pid_is_live(record["pid"]) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        if _pid_is_live(record["pid"]):
            raise RuntimeError("fake AppServer stop did not settle")


def _wrapper_bytes() -> bytes:
    return (
        "#!/bin/sh\n"
        + _WRAPPER_MARKER
        + f'exec {sys.executable!r} -I -m agent_harness.runtime.product_fake_app_server "$@"\n'
    ).encode("ascii")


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
    from agent_harness.providers.codex.process_use import NamespaceDeviceInode

    namespace = NamespaceDeviceInode(device=4, inode=4026531837)
    mount_namespace = NamespaceDeviceInode(device=4, inode=4026531840)
    return ManagerAnchorSnapshot(
        manager_control_group=root,
        user_service_control_group=root,
        user_service_unit_name=f"user@{capsule.runtime_uid}.service",
        user_service_main_pid=os.getpid(),
        main_pid_start_time=1,
        proc_main_pid_cgroup=f"{root}/init.scope",
        manager_cgroup_namespace=namespace,
        observer_cgroup_namespace=namespace,
        manager_mount_namespace=mount_namespace,
        observer_mount_namespace=mount_namespace,
        manager_control_group_root_identity=identity,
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


def _pid_is_live(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except (OSError, ValueError):
        return False
    close = stat_text.rfind(")")
    return close >= 0 and stat_text[close + 2 : close + 3] != "Z"


__all__ = ["ProductOfflineComposition", "prepare_fake_app_server"]
