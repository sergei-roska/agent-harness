"""Offline tests for the journal-first Codex scoped launch path."""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_codex_manager_context import _setup
from test_codex_process_use import _typed_intent_v2
from test_codex_recovery_capsule import _make_v2_capsule, _recapture_v2
from test_invocation_store_v4 import _v4_store

import agent_harness.providers.codex.launch as launch_module
import agent_harness.providers.codex.process_use_launch as process_use_launch_module
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    ProfileHolder,
    ScopeLaunch,
    ScopeSettings,
    acquire_profile_lock_only,
    build_scope_argv,
    try_lock_profile,
)
from agent_harness.providers.codex.manager_context import (
    PinnedManagerAnchor,
    PrelaunchManagerRoot,
    prelaunch_manager_root,
)
from agent_harness.providers.codex.process_use import (
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    decode_process_use_intent_v2,
    expected_unit_description,
)
from agent_harness.providers.codex.process_use_launch import (
    ProcessUseLaunchContext,
    journaled_spawn_scoped,
    new_quota_launch_context,
    new_task_launch_context,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    canonical_capsule_bytes,
)
from agent_harness.runtime.product_offline_composition import (
    ProductOfflineComposition,
    prepare_fake_app_server,
)
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderProcessUseCursor,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUsePage,
    ProviderProcessUseRecord,
)


class _Journal:
    def __init__(self, backing: ProcessUseJournalStore | None = None) -> None:
        self.backing = backing
        self.record: ProviderProcessUseRecord | None = None
        self.event: ProviderProcessUseEvent | None = None
        self.fail_create = False
        self.fail_append = False
        self.append_ack_mutation: str | None = None
        self.post_append_readback: str | None = None

    def create_process_use_intent(
        self, intent: ProviderProcessUseIntent
    ) -> ProviderProcessUseRecord:
        if self.fail_create:
            raise OSError("intent write failed")
        if self.backing is not None:
            self.record = self.backing.create_process_use_intent(intent)
            return self.record
        self.record = ProviderProcessUseRecord(
            intent=intent,
            intent_digest=hashlib.sha256(intent.intent_payload).hexdigest(),
            events=(),
        )
        return self.record

    def get_process_use(self, process_use_id: str) -> ProviderProcessUseRecord | None:
        if self.backing is not None:
            record = self.backing.get_process_use(process_use_id)
        elif self.record is None or self.record.intent.process_use_id != process_use_id:
            return None
        else:
            record = self.record
        if self.event is None or self.post_append_readback is None:
            return record
        mode = self.post_append_readback
        if mode == "exception":
            raise OSError("readback failed")
        if mode == "missing":
            return None
        if record is None:
            return None
        if mode == "sequence":
            event = self.event.model_copy(update={"sequence": 2})
            return record.model_copy(update={"events": (event,)})
        if mode == "kind":
            event = self.event.model_copy(update={"event_kind": "PROVEN_EMPTY"})
            return record.model_copy(update={"events": (event,)})
        if mode == "payload":
            event = self.event.model_copy(update={"event_payload": b"{}"})
            return record.model_copy(update={"events": (event,)})
        if mode == "intent":
            intent = record.intent.model_copy(update={"provider_id": "different-provider"})
            return record.model_copy(update={"intent": intent})
        if mode == "intent_digest":
            return record.model_copy(update={"intent_digest": "0" * 64})
        if mode == "event_digest":
            event = self.event.model_copy(update={"event_digest": "0" * 64})
            return record.model_copy(update={"events": (event,)})
        if mode == "recorded_at":
            event = self.event.model_copy(
                update={"recorded_at": self.event.recorded_at.replace(year=2000)}
            )
            return record.model_copy(update={"events": (event,)})
        return record

    def list_process_uses(
        self,
        runtime_id: str,
        owner_generation: int,
        *,
        limit: int = 64,
        cursor: ProviderProcessUseCursor | None = None,
    ) -> ProviderProcessUsePage:
        raise NotImplementedError

    def append_process_use_event(
        self, event: ProviderProcessUseEventInput
    ) -> ProviderProcessUseEvent:
        if self.fail_append:
            raise OSError("event write acknowledgement lost")
        if self.backing is not None:
            self.event = self.backing.append_process_use_event(event)
            self.record = self.backing.get_process_use(event.process_use_id)
        else:
            self.event = ProviderProcessUseEvent(
                process_use_id=event.process_use_id,
                sequence=event.sequence,
                event_kind=event.event_kind,
                event_payload=event.event_payload,
                event_digest=hashlib.sha256(event.event_payload).hexdigest(),
                recorded_at=event.recorded_at,
            )
            assert self.record is not None
            self.record = ProviderProcessUseRecord(
                intent=self.record.intent,
                intent_digest=self.record.intent_digest,
                events=(self.event,),
            )
        if self.append_ack_mutation is not None:
            updates: dict[str, object] = {
                "process_use_id": "different-process-use",
                "sequence": 2,
                "event_kind": "PROVEN_EMPTY",
                "event_payload": b"{}",
                "event_digest": "0" * 64,
                "recorded_at": self.event.recorded_at.replace(year=2000),
            }
            return self.event.model_copy(
                update={self.append_ack_mutation: updates[self.append_ack_mutation]}
            )
        return self.event


def _sqlite_journal(tmp_path: Path, capsule: RecoveryCapsuleV2) -> _Journal:
    store = _v4_store(tmp_path)
    store.store_generation_capsule(
        capsule.runtime_id,
        capsule.candidate_generation,
        canonical_capsule_bytes(capsule),
    )
    return _Journal(store)


@pytest.mark.asyncio
async def test_journal_profile_lock_acquisition_does_not_touch_systemd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles_root = tmp_path / "profiles"
    profiles_root.mkdir()
    monkeypatch.setattr(
        launch_module,
        "list_profile_units",
        lambda *_args: pytest.fail("lock-only acquisition must not query systemd"),
    )
    monkeypatch.setattr(
        launch_module,
        "stop_unit_and_prove_empty",
        lambda *_args: pytest.fail("lock-only acquisition must not stop units"),
    )
    monkeypatch.setattr(
        launch_module,
        "find_profile_holder",
        lambda *_args: pytest.fail("busy lock must not query the configured systemctl"),
    )
    lock = acquire_profile_lock_only(profiles_root, "alpha")
    assert not isinstance(lock, launch_module.ProfileBusy)
    assert lock.held
    busy = acquire_profile_lock_only(profiles_root, "alpha")
    assert isinstance(busy, launch_module.ProfileBusy)
    assert busy.holder == ProfileHolder()
    lock.release()


def _root_context(capsule: RecoveryCapsuleV2, setup: tuple[Any, ...]) -> Callable[..., Any]:
    @asynccontextmanager
    async def capture(_: RecoveryCapsuleV2) -> AsyncIterator[PrelaunchManagerRoot]:
        async with prelaunch_manager_root(capsule, **setup[7]) as root:
            yield root

    return capture


def _scope_and_lock(
    capsule: RecoveryCapsuleV2,
    context: ProcessUseLaunchContext,
) -> tuple[ScopeLaunch, Any]:
    profile_id = context.identity.unit_name.removeprefix("agent-harness-").split("-", 1)[0]
    lock = try_lock_profile(Path(capsule.profiles_root.path), profile_id)
    assert lock is not None
    settings = ScopeSettings(
        systemd_run=Path(capsule.scope.systemd_run),
        systemctl=Path(capsule.scope.systemctl),
        env_binary=Path(capsule.scope.env_binary),
        launcher_path=capsule.scope.launcher_path,
        runtime_dir=Path(capsule.runtime_dir.path),
        cgroup_root=Path(capsule.cgroup_root.path),
        command_timeout=capsule.scope.command_timeout,
        stop_timeout=capsule.scope.stop_timeout,
        kill_wait=capsule.scope.kill_wait,
        join_timeout=capsule.scope.join_timeout,
        poll_interval=capsule.scope.poll_interval,
    )
    return (
        ScopeLaunch(settings, lock, context.identity.launch_token, context),
        lock,
    )


def _codex_argv(capsule: RecoveryCapsuleV2) -> tuple[str, ...]:
    codex = next(item for item in capsule.executables if item.name == "codex")
    return (codex.identity.physical.path, "app-server")


async def _empty_inventory(*_args: Any) -> tuple[str, ...]:
    return ()


class _UnitObserver:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, intent: Any, _parent: Any, _capsule: Any, _anchor: Any) -> Any:
        self.calls += 1
        if self.calls == 1:
            return UnitAbsentObservation(
                status="ABSENT",
                unit_name=intent.unit_name,
                load_state="not-found",
                observed_at=datetime.now(UTC),
            )
        return UnitPresentActiveObservation(
            status="PRESENT_ACTIVE",
            unit_id=intent.unit_name,
            unit_name=intent.unit_name,
            description=expected_unit_description(
                intent.process_use_id, intent.launch_token, intent.capsule_digest
            ),
            slice="codex.slice",
            invocation_id="0123456789abcdef0123456789abcdef",
            load_state="loaded",
            active_state="active",
            sub_state="running",
            job_id=0,
            job_path="/",
            control_group=intent.expected_control_group,
            observed_at=datetime.now(UTC),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["task", "quota"])
async def test_journaled_scope_retains_intent_before_spawn_and_appends_observed(
    tmp_path: Path, lane: str
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _sqlite_journal(tmp_path, capsule)
    async with _root_context(capsule, setup)(capsule) as manager_root:
        expected_manager_anchor = manager_root.anchor.before
    if lane == "task":
        context = new_task_launch_context(
            capsule,
            journal,
            base.invocation_key,
            "alpha",
            expected_manager_anchor_identity=expected_manager_anchor,
        )
    else:
        context = new_quota_launch_context(
            capsule,
            journal,
            "quota.observation.1",
            "alpha",
            expected_manager_anchor_identity=expected_manager_anchor,
        )
    scope, lock = _scope_and_lock(capsule, context)
    observer = _UnitObserver()
    spawn_calls: list[tuple[str, ...]] = []

    async def spawn(
        actual_scope: ScopeLaunch,
        argv: tuple[str, ...],
        env: dict[str, str],
        cwd: str,
        description: str,
        limit: int,
    ) -> Any:
        assert journal.record is not None and not journal.record.events
        assert journal.record.intent.process_use_id.startswith("codex.process-use.")
        command = build_scope_argv(actual_scope, argv, env, description=description)
        spawn_calls.append(command)
        assert f"--unit={actual_scope.unit}" in command
        assert "--slice=codex.slice" in command
        assert f"--description={description}" in command
        assert actual_scope.process_use_context is not None
        scoped_context = cast(ProcessUseLaunchContext, actual_scope.process_use_context)
        assert scoped_context.identity.launch_token in description
        assert limit > 0 and cwd == "/tmp"
        return SimpleNamespace(pid=123)

    try:
        process = await journaled_spawn_scoped(
            scope,
            _codex_argv(capsule),
            {"PATH": "/usr/bin"},
            "/tmp",
            _manager_capture=_root_context(capsule, setup),
            _unit_inventory=_empty_inventory,
            _unit_observer=observer,
            _spawn=spawn,
        )
    finally:
        lock.release()
    assert process.pid == 123
    assert journal.record is not None and journal.event is not None
    assert journal.event.event_kind == "OBSERVED"
    assert journal.record.events == (journal.event,)
    assert len(spawn_calls) == 1
    if lane == "task":
        retained = decode_process_use_intent_v2(
            journal.record.intent.intent_payload, journal.record.intent, capsule
        )
        assert retained.purpose == "TASK_ATTEMPT"
        assert retained.invocation_key == base.invocation_key
    else:
        retained = decode_process_use_intent_v2(
            journal.record.intent.intent_payload, journal.record.intent, capsule
        )
        assert retained.purpose == "QUOTA_OBSERVATION"
        assert retained.quota_observation_id == "quota.observation.1"


@pytest.mark.asyncio
async def test_private_offline_composition_retains_intent_before_fake_spawn_and_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    codex_path = Path(
        next(item for item in capsule.executables if item.name == "codex").identity.physical.path
    )
    replacement = tmp_path / "fixed-fake-codex"
    prepare_fake_app_server(replacement)
    codex_path.write_bytes(replacement.read_bytes())
    codex_path.chmod(0o700)
    capsule = _recapture_v2(capsule)
    base = _typed_intent_v2(capsule)
    journal = _sqlite_journal(tmp_path, capsule)
    composition = ProductOfflineComposition()
    context = new_task_launch_context(
        capsule,
        journal,
        base.invocation_key,
        "alpha",
        offline_composition=composition,
    )
    scope, lock = _scope_and_lock(capsule, context)
    profile = capsule.profiles[0]
    fake_process = SimpleNamespace(pid=os.getpid())

    async def fake_create_subprocess_exec(*_args: object, **_kwargs: object) -> Any:
        assert journal.record is not None and not journal.record.events
        return fake_process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)
    try:
        process = await journaled_spawn_scoped(
            scope,
            _codex_argv(capsule),
            {"HOME": profile.home.path, "PATH": "/usr/bin"},
            profile.home.path,
        )
    finally:
        lock.release()

    assert cast(Any, process) is fake_process
    assert journal.record is not None and journal.event is not None
    assert journal.event.event_kind == "OBSERVED"
    assert journal.event.sequence == 1
    assert journal.record.events == (journal.event,)
    retained = decode_process_use_intent_v2(
        journal.record.intent.intent_payload, journal.record.intent, capsule
    )
    assert retained.purpose == "TASK_ATTEMPT"
    assert retained.invocation_key == base.invocation_key
    state_file = (
        Path(profile.profile_root.path) / ".offline-process-use" / f"{retained.unit_name}.json"
    )
    state_file.unlink()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "pid",
        "cgroup2_mount_id",
        "observer_mount_namespace",
        "observer_cgroup_namespace_device",
    ],
)
async def test_changed_manager_anchor_refuses_before_intent_or_spawn(
    tmp_path: Path, change: str
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _sqlite_journal(tmp_path, capsule)
    async with _root_context(capsule, setup)(capsule) as manager_root:
        pinned_snapshot = manager_root.anchor.before
        capsule_digest = manager_root.anchor.capsule_digest
    updates: dict[str, Any] = {
        "pid": {"user_service_main_pid": pinned_snapshot.user_service_main_pid + 1},
        "cgroup2_mount_id": {"cgroup2_mount_id": pinned_snapshot.cgroup2_mount_id + 1},
        "observer_mount_namespace": {
            "observer_mount_namespace": pinned_snapshot.observer_mount_namespace.model_copy(
                update={"inode": pinned_snapshot.observer_mount_namespace.inode + 1}
            )
        },
        "observer_cgroup_namespace_device": {
            "observer_cgroup_namespace": pinned_snapshot.observer_cgroup_namespace.model_copy(
                update={"device": pinned_snapshot.observer_cgroup_namespace.device + 1}
            )
        },
    }
    changed_snapshot = pinned_snapshot.model_copy(update=updates[change])

    async def revalidate_changed_manager() -> Any:
        return changed_snapshot

    changed_anchor = PinnedManagerAnchor(
        before=changed_snapshot,
        _capsule_digest=capsule_digest,
        _revalidator=revalidate_changed_manager,
        _held_fds=(),
    )

    @asynccontextmanager
    async def changed_manager_capture(_: RecoveryCapsuleV2) -> AsyncIterator[PrelaunchManagerRoot]:
        try:
            yield PrelaunchManagerRoot(
                changed_snapshot.manager_control_group,
                changed_snapshot.manager_control_group_root_identity,
                changed_anchor,
            )
        finally:
            changed_anchor._close()

    context = new_task_launch_context(
        capsule,
        journal,
        base.invocation_key,
        "alpha",
        expected_manager_anchor_identity=pinned_snapshot,
    )
    scope, lock = _scope_and_lock(capsule, context)
    spawn_calls: list[str] = []

    async def spawn(*_args: Any) -> Any:
        spawn_calls.append("spawn")
        return SimpleNamespace(pid=123)

    try:
        with pytest.raises(
            LaunchBoundaryUnavailableError,
            match="differs from the retained owner pin",
        ):
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {"PATH": "/usr/bin"},
                "/tmp",
                _manager_capture=changed_manager_capture,
                _unit_inventory=_empty_inventory,
                _unit_observer=_UnitObserver(),
                _spawn=spawn,
            )
    finally:
        lock.release()

    assert journal.record is None
    assert spawn_calls == []


@pytest.mark.asyncio
async def test_reconstructed_duplicate_process_use_id_refuses_before_second_spawn(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _sqlite_journal(tmp_path, capsule)
    first_context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    first_scope, first_lock = _scope_and_lock(capsule, first_context)
    observer = _UnitObserver()
    spawn_calls: list[str] = []

    async def spawn(*_args: Any) -> Any:
        spawn_calls.append("spawn")
        return SimpleNamespace(pid=123)

    try:
        await journaled_spawn_scoped(
            first_scope,
            _codex_argv(capsule),
            {"PATH": "/usr/bin"},
            "/tmp",
            _manager_capture=_root_context(capsule, setup),
            _unit_inventory=_empty_inventory,
            _unit_observer=observer,
            _spawn=spawn,
        )
    finally:
        first_lock.release()

    duplicate_context = ProcessUseLaunchContext(
        capsule,
        journal,
        first_context.identity,
        invocation_key=base.invocation_key,
    )
    duplicate_scope, duplicate_lock = _scope_and_lock(capsule, duplicate_context)
    try:
        with pytest.raises(LaunchBoundaryUnavailableError, match="durably acknowledged"):
            await journaled_spawn_scoped(
                duplicate_scope,
                _codex_argv(capsule),
                {"PATH": "/usr/bin"},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=_UnitObserver(),
                _spawn=spawn,
            )
    finally:
        duplicate_lock.release()

    retained = journal.get_process_use(first_context.identity.process_use_id)
    assert retained is not None and len(retained.events) == 1
    assert retained.events[0].event_kind == "OBSERVED"
    assert spawn_calls == ["spawn"]


@pytest.mark.asyncio
async def test_intent_write_failure_refuses_spawn(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _Journal()
    journal.fail_create = True
    context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    observer = _UnitObserver()
    spawned = False

    async def spawn(*_args: Any) -> Any:
        nonlocal spawned
        spawned = True
        return SimpleNamespace(pid=123)

    try:
        with pytest.raises(LaunchBoundaryUnavailableError):
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=observer,
                _spawn=spawn,
            )
    finally:
        lock.release()
    assert not spawned
    assert journal.record is None


@pytest.mark.asyncio
async def test_ambiguous_join_keeps_intent_unresolved(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _Journal()
    context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    observer = _UnitObserver()

    async def ambiguous_spawn(*_args: Any) -> Any:
        raise LaunchBoundaryUnavailableError("join acknowledgement was lost", contained=False)

    try:
        with pytest.raises(LaunchBoundaryUnavailableError):
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=observer,
                _spawn=ambiguous_spawn,
            )
    finally:
        lock.release()
    assert journal.record is not None and journal.record.events == ()
    assert observer.calls == 1


@pytest.mark.asyncio
async def test_observed_append_failure_leaves_exact_intent_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    journal = _Journal()
    journal.fail_append = True
    context = new_quota_launch_context(capsule, journal, "quota.observation.2", "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    observer = _UnitObserver()
    killed: list[int] = []
    monkeypatch.setattr(
        os,
        "killpg",
        lambda pid, _signal: killed.append(pid),
    )
    process = SimpleNamespace(pid=987654321)

    async def wait() -> None:
        return None

    process.wait = wait

    async def spawn(*_args: Any) -> Any:
        assert journal.record is not None
        return process

    try:
        with pytest.raises(LaunchBoundaryUnavailableError):
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=observer,
                _spawn=spawn,
            )
    finally:
        lock.release()
    assert journal.record is not None
    assert journal.record.intent.process_use_id == context.identity.process_use_id
    assert journal.record.events == ()
    assert journal.event is None
    assert killed == [process.pid]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source, corruption",
    [
        ("readback", "missing"),
        ("readback", "sequence"),
        ("readback", "kind"),
        ("readback", "payload"),
        ("readback", "intent"),
        ("readback", "intent_digest"),
        ("readback", "event_digest"),
        ("readback", "recorded_at"),
        ("readback", "exception"),
        ("ack", "process_use_id"),
        ("ack", "sequence"),
        ("ack", "event_kind"),
        ("ack", "event_payload"),
        ("ack", "event_digest"),
        ("ack", "recorded_at"),
    ],
)
async def test_observed_confirmation_failure_kills_spawn_and_refuses_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    corruption: str,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    journal = _Journal()
    if source == "ack":
        journal.append_ack_mutation = corruption
    else:
        journal.post_append_readback = corruption
    context = new_task_launch_context(
        capsule, journal, _typed_intent_v2(capsule).invocation_key, "alpha"
    )
    scope, lock = _scope_and_lock(capsule, context)
    killed: list[int] = []
    monkeypatch.setattr(os, "killpg", lambda pid, _signal: killed.append(pid))
    process = SimpleNamespace(pid=987654322)

    async def wait() -> None:
        return None

    process.wait = wait
    spawn_calls = 0

    async def spawn(*_args: Any) -> Any:
        nonlocal spawn_calls
        spawn_calls += 1
        return process

    try:
        with pytest.raises(LaunchBoundaryUnavailableError, match="remains unresolved") as raised:
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=_UnitObserver(),
                _spawn=spawn,
            )
        if source == "ack":
            assert isinstance(raised.value.__cause__, ValueError)
            assert str(raised.value.__cause__) == (
                "OBSERVED append acknowledgement differs from its payload"
            )
    finally:
        lock.release()

    assert spawn_calls == 1
    assert killed == [process.pid]
    assert journal.record is not None and len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_exact_preexisting_unit_refuses_without_spawn(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    base = _typed_intent_v2(capsule)
    journal = _Journal()
    context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    spawned = False

    async def existing_unit(intent: Any, *_args: Any) -> UnitPresentActiveObservation:
        return UnitPresentActiveObservation(
            status="PRESENT_ACTIVE",
            unit_id=intent.unit_name,
            unit_name=intent.unit_name,
            description=expected_unit_description(
                intent.process_use_id, intent.launch_token, intent.capsule_digest
            ),
            slice="codex.slice",
            invocation_id="0123456789abcdef0123456789abcdef",
            load_state="loaded",
            active_state="active",
            sub_state="running",
            job_id=0,
            job_path="/",
            control_group=intent.expected_control_group,
            observed_at=datetime.now(UTC),
        )

    async def spawn(*_args: Any) -> Any:
        nonlocal spawned
        spawned = True
        return SimpleNamespace(pid=987654321)

    try:
        with pytest.raises(LaunchBoundaryUnavailableError):
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=_root_context(capsule, setup),
                _unit_inventory=_empty_inventory,
                _unit_observer=existing_unit,
                _spawn=spawn,
            )
    finally:
        lock.release()
    assert not spawned
    assert journal.record is not None and journal.record.events == ()


@pytest.mark.asyncio
async def test_existing_profile_unit_is_read_only_fence_before_intent(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    base = _typed_intent_v2(capsule)
    journal = _Journal()
    context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    unit = "agent-harness-alpha-unowned.scope"
    inventory_calls: list[str] = []

    async def inventory(_settings: ScopeSettings, profile_id: str) -> tuple[str, ...]:
        inventory_calls.append(profile_id)
        return (unit,)

    @asynccontextmanager
    async def manager_capture(*_args: Any) -> AsyncIterator[PrelaunchManagerRoot]:
        pytest.fail("manager capture must follow the empty profile inventory")
        yield cast(PrelaunchManagerRoot, None)

    async def spawn(*_args: Any) -> Any:
        pytest.fail("existing profile scope must not launch")

    try:
        with pytest.raises(LaunchBoundaryUnavailableError) as refused:
            await journaled_spawn_scoped(
                scope,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=manager_capture,
                _unit_inventory=inventory,
                _spawn=spawn,
            )
    finally:
        lock.release()
    assert refused.value.contained is False
    assert inventory_calls == ["alpha"]
    assert journal.record is None


@pytest.mark.asyncio
async def test_capsule_scope_bounds_are_checked_before_manager_capture(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    base = _typed_intent_v2(capsule)
    context = new_task_launch_context(capsule, _Journal(), base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    mismatched = ScopeLaunch(
        replace(scope.settings, launcher_path="/different/path"),
        lock,
        context.identity.launch_token,
        context,
    )
    manager_called = False

    @asynccontextmanager
    async def manager_capture(_: RecoveryCapsuleV2) -> AsyncIterator[PrelaunchManagerRoot]:
        nonlocal manager_called
        manager_called = True
        raise AssertionError("manager capture must not start for mismatched scope settings")
        yield cast(PrelaunchManagerRoot, None)

    try:
        with pytest.raises(LaunchBoundaryUnavailableError):
            await journaled_spawn_scoped(
                mismatched,
                _codex_argv(capsule),
                {},
                "/tmp",
                _manager_capture=manager_capture,
            )
    finally:
        lock.release()
    assert not manager_called


@pytest.mark.asyncio
async def test_spawn_scoped_routes_explicit_context_to_journal_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    base = _typed_intent_v2(capsule)
    journal = _Journal()
    context = new_task_launch_context(capsule, journal, base.invocation_key, "alpha")
    scope, lock = _scope_and_lock(capsule, context)
    called = False
    expected = SimpleNamespace(pid=456)

    async def journaled(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        assert args[0] is scope
        return expected

    monkeypatch.setattr(process_use_launch_module, "journaled_spawn_scoped", journaled)
    try:
        from agent_harness.providers.codex.launch import spawn_scoped

        process = await spawn_scoped(scope, ("codex",), {}, "/tmp")
    finally:
        lock.release()
    assert called
    assert id(process) == id(expected)
