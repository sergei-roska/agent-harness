"""Offline tests for the parent-owned Codex process supervisor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from test_codex_recovery_capsule import _make_v2_capsule

import agent_harness.providers.codex.process_supervisor as supervisor_module
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    LaunchSpec,
)
from agent_harness.providers.codex.launch import (
    ProfileLockDuplicate,
    ScopeLaunch,
    ScopeSettings,
    try_lock_profile,
)
from agent_harness.providers.codex.process_supervisor import (
    ProcessScopeSupervisor,
    Resolution,
)
from agent_harness.providers.codex.process_use import new_process_use_unit_identity
from agent_harness.providers.codex.process_use_launch import ProcessUseLaunchContext


class _Journal:
    def create_process_use_intent(self, *_args: Any) -> None:
        return None

    def append_process_use_event(self, *_args: Any) -> None:
        return None

    def get_process_use(self, *_args: Any) -> None:
        return None


class _Writer:
    def __init__(self) -> None:
        self.closed = False
        self.waited = False

    def write(self, _data: bytes) -> None:
        return None

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        self.waited = True


class _Reader:
    async def read(self, _size: int = -1) -> bytes:
        return b""

    async def readline(self) -> bytes:
        return b""


class _Process:
    def __init__(self) -> None:
        self.stdin = _Writer()
        self.stdout = _Reader()
        self.stderr = _Reader()
        self.returncode: int | None = None
        self.exited = asyncio.Event()
        self.wait_calls = 0

    def exit(self) -> None:
        self.returncode = 0
        self.exited.set()

    async def wait(self) -> int:
        self.wait_calls += 1
        await self.exited.wait()
        return 0


def _build(tmp_path: Path) -> tuple[ProcessScopeSupervisor, Any, ProfileLockDuplicate, ScopeLaunch]:
    capsule = _make_v2_capsule(tmp_path)
    profile_id = capsule.profiles[0].profile_id
    source = try_lock_profile(Path(capsule.profiles_root.path), profile_id)
    assert source is not None
    duplicate = source.duplicate_for_supervisor()
    identity = new_process_use_unit_identity(profile_id)
    context = ProcessUseLaunchContext(
        capsule, cast(Any, _Journal()), identity, quota_observation_id="quota.one"
    )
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
    scope = ScopeLaunch(settings, duplicate, identity.launch_token, context)
    codex = next(item for item in capsule.executables if item.name == "codex")
    spec = LaunchSpec((codex.identity.physical.path, "app-server"), {}, str(tmp_path), scope)
    supervisor = ProcessScopeSupervisor(spec)
    return supervisor, source, duplicate, scope


async def test_child_receives_only_exact_restricted_stream_wrappers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()

    async def spawn(*_args: Any, **_kwargs: Any) -> _Process:
        return process

    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    streams = await supervisor.start()
    assert type(streams) is AppServerStreams
    assert type(streams.stdin) is AppServerStdin
    assert type(streams.stdout) is AppServerReader
    assert type(streams.stderr) is AppServerReader
    assert not any(hasattr(streams, name) for name in ("process", "scope", "fd", "stop", "kill"))
    assert not any(hasattr(streams.stdin, name) for name in ("transport", "process", "close", "fd"))
    process.exit()
    monkeypatch.setattr(supervisor_module, "stop_unit_and_prove_empty", _empty)
    assert (await supervisor.finish(session_joined=True)).resolution is Resolution.RESOLVED
    assert not duplicate.held
    source.release()


async def _empty(_settings: ScopeSettings, _unit: str) -> bool:
    return True


async def test_launch_refuses_missing_scope_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    supervisor = ProcessScopeSupervisor(LaunchSpec(("/bin/true",), {}, str(tmp_path)))
    called = False

    async def spawn(*_args: Any, **_kwargs: Any) -> _Process:
        nonlocal called
        called = True
        return _Process()

    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    with pytest.raises(Exception, match="scoped launch"):
        await supervisor.start()
    assert not called
    assert duplicate.held
    duplicate.release()
    source.release()


async def test_finish_joins_process_and_stops_exact_unit_before_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    seen: list[str] = []

    async def stop(_settings: ScopeSettings, unit: str) -> bool:
        seen.append(unit)
        return True

    monkeypatch.setattr(supervisor_module, "stop_unit_and_prove_empty", stop)
    process.exit()
    result = await supervisor.finish(session_joined=True)
    assert result.resolution is Resolution.RESOLVED
    assert result.returncode == 0
    assert seen == [scope.unit_full]
    assert process.stdin.closed and process.stdin.waited
    assert not duplicate.held
    source.release()


async def _resolved(value: Any) -> Any:
    return value


async def test_abort_unknown_emptiness_retains_lock_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    units: list[str] = []

    async def stop(_settings: ScopeSettings, unit: str) -> bool:
        units.append(unit)
        return False

    monkeypatch.setattr(supervisor_module, "stop_unit_and_prove_empty", stop)
    first = await supervisor.abort(session_joined=True)
    second = await supervisor.abort(session_joined=True)
    assert first == second
    assert first.resolution is Resolution.UNRESOLVED
    assert units == [scope.unit_full]
    assert duplicate.held
    process.exited.set()
    source.release()
    duplicate.release()


async def test_caller_cancellation_waits_for_parent_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    gate = asyncio.Event()

    async def stop(_settings: ScopeSettings, _unit: str) -> bool:
        await gate.wait()
        process.exit()
        return True

    monkeypatch.setattr(supervisor_module, "stop_unit_and_prove_empty", stop)
    completion = asyncio.create_task(supervisor.abort(session_joined=True))
    await asyncio.sleep(0)
    completion.cancel()
    await asyncio.sleep(0)
    assert not completion.done()
    assert duplicate.held
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await completion
    assert not duplicate.held
    source.release()


async def test_blocked_watcher_prevents_terminal_result_and_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    stop_called = False

    gate = asyncio.Event()

    async def stop(_settings: ScopeSettings, _unit: str) -> bool:
        nonlocal stop_called
        stop_called = True
        await gate.wait()
        return True

    monkeypatch.setattr(supervisor_module, "stop_unit_and_prove_empty", stop)
    completion = asyncio.create_task(supervisor.finish(session_joined=True))
    await asyncio.sleep(0)
    assert not completion.done()
    assert not stop_called
    assert duplicate.held
    process.exit()
    gate.set()
    assert (await completion).resolution is Resolution.RESOLVED
    source.release()
