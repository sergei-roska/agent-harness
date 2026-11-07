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
    LaunchBoundaryUnavailableError,
    ProfileLockDuplicate,
    ScopeLaunch,
    ScopeSettings,
    try_lock_profile,
)
from agent_harness.providers.codex.process_supervisor import (
    ProcessScopeSupervisor,
    Resolution,
    ScopeResolutionRequest,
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
        self.close_gate: asyncio.Event | None = None

    def write(self, _data: bytes) -> None:
        return None

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        if self.close_gate is not None:
            await self.close_gate.wait()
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
    settings = ScopeSettings(
        systemd_run=settings.systemd_run,
        systemctl=settings.systemctl,
        env_binary=settings.env_binary,
        launcher_path=settings.launcher_path,
        runtime_dir=settings.runtime_dir,
        cgroup_root=settings.cgroup_root,
        command_timeout=0.05,
        stop_timeout=0.05,
        kill_wait=settings.kill_wait,
        join_timeout=settings.join_timeout,
        poll_interval=settings.poll_interval,
    )
    scope = ScopeLaunch(settings, duplicate, identity.launch_token, context)
    codex = next(item for item in capsule.executables if item.name == "codex")
    spec = LaunchSpec((codex.identity.physical.path, "app-server"), {}, str(tmp_path), scope)
    supervisor = ProcessScopeSupervisor(spec, request_id="request.one", result_id="result.one")
    return supervisor, source, duplicate, scope


def _request(resolution: str = "ABORT") -> ScopeResolutionRequest:
    return ScopeResolutionRequest("request.one", "result.one", resolution)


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
    result = await supervisor.finish(_request("FINISH"))
    assert result.resolution is Resolution.UNRESOLVED
    assert "fresh emptiness evidence" in result.reason
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_launch_refuses_missing_scope_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _supervisor, source, duplicate, _scope = _build(tmp_path)
    supervisor = ProcessScopeSupervisor(
        LaunchSpec(("/bin/true",), {}, str(tmp_path)),
        request_id="request.one",
        result_id="result.one",
    )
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


async def test_finish_retains_lock_when_exact_emptiness_authority_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    process.exit()
    result = await supervisor.finish(_request("FINISH"))
    assert result.resolution is Resolution.UNRESOLVED
    assert process.stdin.closed and process.stdin.waited
    assert duplicate.held
    source.release()
    duplicate.release()


async def _resolved(value: Any) -> Any:
    return value


async def test_abort_without_exact_authority_is_unresolved_and_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    first = await supervisor.abort(_request())
    second = await supervisor.abort(_request())
    assert first == second
    assert first.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert supervisor._watcher is not None and supervisor._watcher.done()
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
    process.stdin.close_gate = gate
    completion = asyncio.create_task(supervisor.abort(_request()))
    await asyncio.sleep(0)
    completion.cancel()
    await asyncio.sleep(0)
    assert not completion.done()
    assert duplicate.held
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await completion
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_blocked_watcher_prevents_terminal_result_and_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    completion = asyncio.create_task(supervisor.finish(_request("FINISH")))
    await asyncio.sleep(0)
    assert not completion.done()
    assert duplicate.held
    result = await completion
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert supervisor._watcher is not None and supervisor._watcher.done()
    source.release()
    duplicate.release()


async def test_completion_waits_for_inflight_spawn_before_resolving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    gate = asyncio.Event()

    async def spawn(*_args: Any, **_kwargs: Any) -> _Process:
        await gate.wait()
        return process

    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    launching = asyncio.create_task(supervisor.start())
    await asyncio.sleep(0)
    completion = asyncio.create_task(supervisor.abort(_request()))
    await asyncio.sleep(0)
    assert not launching.done()
    assert not completion.done()
    assert duplicate.held
    gate.set()
    await launching
    result = await completion
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert cast(Any, supervisor._process) is process
    source.release()
    duplicate.release()


async def test_concurrent_identical_completion_requests_share_one_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    gate = asyncio.Event()
    process.stdin.close_gate = gate
    request = _request("FINISH")
    first = asyncio.create_task(supervisor.finish(request))
    await asyncio.sleep(0)
    completion = supervisor._completion
    assert completion is not None
    second = asyncio.create_task(supervisor.finish(request))
    await asyncio.sleep(0)
    assert supervisor._completion is completion
    assert not first.done() and not second.done()
    assert duplicate.held
    process.exit()
    gate.set()
    first_result, second_result = await asyncio.gather(first, second)
    assert first_result == second_result
    assert first_result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_conflicting_concurrent_completion_request_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    gate = asyncio.Event()
    process.stdin.close_gate = gate
    first = asyncio.create_task(supervisor.finish(_request("FINISH")))
    await asyncio.sleep(0)
    with pytest.raises(ValueError, match="another identity or kind"):
        await supervisor.abort(_request("ABORT"))
    assert not first.done()
    assert duplicate.held
    process.exit()
    gate.set()
    result = await first
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_partial_start_failure_joins_watcher_and_retains_process_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    process.stdout = cast(Any, None)
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    with pytest.raises(LaunchBoundaryUnavailableError, match="all stdio pipes"):
        await supervisor.start()
    watcher = supervisor._watcher
    assert watcher is not None and not watcher.done()
    result = await supervisor.abort(_request())
    assert result.resolution is Resolution.UNRESOLVED
    assert process.stdin.closed and process.stdin.waited
    assert watcher.done()
    assert cast(Any, supervisor._process) is process
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_resolution_request_is_bound_and_cannot_change_kind_or_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    process.exit()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    with pytest.raises(TypeError, match="exact provider-layer resolution request"):
        await supervisor.abort(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="does not match this launch result"):
        await supervisor.abort(ScopeResolutionRequest("request.other", "result.one", "ABORT"))
    with pytest.raises(ValueError, match="does not match this launch result"):
        await supervisor.abort(ScopeResolutionRequest("request.one", "result.other", "ABORT"))
    request = _request("FINISH")
    result = await supervisor.finish(request)
    assert result.resolution is Resolution.UNRESOLVED
    assert await supervisor.finish(request) == result
    with pytest.raises(ValueError, match="another identity or kind"):
        await supervisor.abort(_request("ABORT"))
    assert duplicate.held
    source.release()
    duplicate.release()
