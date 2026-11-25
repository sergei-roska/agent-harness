"""Offline tests for the parent-owned Codex process supervisor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal, cast

import pytest
from test_codex_manager_context import _setup
from test_codex_process_use_launch import (
    _codex_argv,
    _empty_inventory,
    _root_context,
    _scope_and_lock,
    _UnitObserver,
)
from test_codex_process_use_launch import (
    _Journal as _ProcessUseJournal,
)
from test_codex_recovery_capsule import _make_v2_capsule

import agent_harness.providers.codex.process_supervisor as supervisor_module
import agent_harness.providers.codex.process_use_launch as process_use_launch_module
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    ExternalAppServerClient,
    LaunchSpec,
    OutgoingVerdict,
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
from agent_harness.providers.codex.process_use_launch import (
    ProcessUseLaunchContext,
    new_quota_launch_context,
)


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
        self.waited_event = asyncio.Event()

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
        self.waited_event.set()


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


def _build_journaled(
    tmp_path: Path,
) -> tuple[
    ProcessScopeSupervisor,
    Any,
    ProfileLockDuplicate,
    ScopeLaunch,
    Any,
    tuple[Any, ...],
    _ProcessUseJournal,
]:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    journal = _ProcessUseJournal()
    context = new_quota_launch_context(capsule, journal, "quota.observation.9", "alpha")
    source_scope, source = _scope_and_lock(capsule, context)
    duplicate = source.duplicate_for_supervisor()
    scope = ScopeLaunch(
        source_scope.settings,
        duplicate,
        context.identity.launch_token,
        context,
    )
    spec = LaunchSpec(_codex_argv(capsule), {"PATH": "/usr/bin"}, "/tmp", scope)
    supervisor = ProcessScopeSupervisor(
        spec, request_id="request.journal", result_id="result.journal"
    )
    return supervisor, source, duplicate, scope, capsule, setup, journal


def _patch_journaled_launch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    supervisor: ProcessScopeSupervisor,
    capsule: Any,
    setup: tuple[Any, ...],
    process: _Process,
    observer: _UnitObserver | None = None,
    join: Any = None,
    spawn: Any = None,
) -> None:
    monkeypatch.setattr(
        ScopeSettings,
        "launcher_environment",
        lambda settings: {
            "PATH": settings.launcher_path,
            "XDG_RUNTIME_DIR": str(settings.runtime_dir),
        },
    )

    async def create_process(*_args: Any, **_kwargs: Any) -> _Process:
        return process

    launch_asyncio = cast(Any, process_use_launch_module).asyncio
    monkeypatch.setattr(launch_asyncio, "create_subprocess_exec", create_process)
    if join is not None:
        monkeypatch.setattr(process_use_launch_module, "_await_join", join)
    actual = process_use_launch_module.journaled_spawn_scoped

    async def controlled(
        scope: ScopeLaunch,
        argv: Any,
        env: Any,
        cwd: str,
        *,
        limit: int = 2**16,
        _on_spawn: Any = None,
        **kwargs: Any,
    ) -> Any:
        spawn_options = {} if spawn is None else {"_spawn": spawn}
        return await actual(
            scope,
            argv,
            env,
            cwd,
            limit=limit,
            _manager_capture=_root_context(capsule, setup),
            _unit_inventory=_empty_inventory,
            _unit_observer=observer if observer is not None else _UnitObserver(),
            _on_spawn=_on_spawn,
            **spawn_options,
            **kwargs,
        )

    monkeypatch.setattr(process_use_launch_module, "journaled_spawn_scoped", controlled)


def _request(resolution: Literal["FINISH", "ABORT"] = "ABORT") -> ScopeResolutionRequest:
    return ScopeResolutionRequest("request.one", "result.one", resolution)


def _external_session(supervisor: ProcessScopeSupervisor) -> ExternalAppServerClient:
    session = getattr(supervisor, "_test_external_session", None)
    if session is None:
        streams = supervisor._streams
        assert streams is not None
        session = ExternalAppServerClient(
            streams,
            check_outgoing=lambda _method, _params: OutgoingVerdict(True),
        )
        setattr(supervisor, "_test_external_session", session)
    return cast(ExternalAppServerClient, session)


async def _session_join(supervisor: ProcessScopeSupervisor) -> Any:
    if supervisor._streams is None:
        return None
    receipt = await _external_session(supervisor).close()
    assert receipt is not None
    return receipt


async def _finish(supervisor: ProcessScopeSupervisor, request: ScopeResolutionRequest) -> Any:
    return await supervisor.finish(request, session_join=await _session_join(supervisor))


async def _abort(supervisor: ProcessScopeSupervisor, request: ScopeResolutionRequest) -> Any:
    return await supervisor.abort(request, session_join=await _session_join(supervisor))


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
    result = await _finish(supervisor, _request("FINISH"))
    assert result.resolution is Resolution.UNRESOLVED
    assert "fresh emptiness evidence" in result.reason
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_launch_reads_app_server_lines_up_to_the_configured_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Live run: a 66 KB item/completed line failed the session at the asyncio 64 KiB default.
    default, source, duplicate, _scope = _build(tmp_path)
    supervisor = ProcessScopeSupervisor(
        default._launch_spec,
        request_id="request.one",
        result_id="result.one",
        max_line_bytes=4 * 1024 * 1024,
    )
    process = _Process()
    limits: list[object] = []

    async def spawn(*_args: Any, **kwargs: Any) -> _Process:
        limits.append(kwargs.get("limit"))
        return process

    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    await supervisor.start()
    assert limits == [4 * 1024 * 1024]
    process.exit()
    await _finish(supervisor, _request("FINISH"))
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
    with pytest.raises(ValueError, match="exact session join receipt"):
        await supervisor.finish(_request("FINISH"))
    assert not process.stdin.closed
    assert supervisor._resolution_result is None
    result = await _finish(supervisor, _request("FINISH"))
    assert result.resolution is Resolution.UNRESOLVED
    assert process.stdin.closed and process.stdin.waited
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_foreign_session_join_receipt_cannot_resolve_parent_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    process.exit()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    unrelated_streams = AppServerStreams(
        AppServerStdin(cast(Any, object())),
        AppServerReader(asyncio.StreamReader()),
        AppServerReader(asyncio.StreamReader()),
    )
    unrelated_session = ExternalAppServerClient(
        unrelated_streams,
        check_outgoing=lambda _method, _params: OutgoingVerdict(True),
    )
    unrelated_receipt = await unrelated_session.close()
    assert unrelated_receipt is not None
    with pytest.raises(ValueError, match="exact session join receipt"):
        await supervisor.finish(_request("FINISH"), session_join=unrelated_receipt)
    assert not process.stdin.closed
    assert supervisor._resolution_result is None

    result = await _finish(supervisor, _request("FINISH"))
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
    first = await _abort(supervisor, _request())
    second = await _abort(supervisor, _request())
    assert first == second
    assert first.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert supervisor._watcher is not None and supervisor._watcher.done()
    source.release()
    duplicate.release()


async def test_caller_cancellation_waits_for_parent_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _Process()
    gate = asyncio.Event()
    process.stdin.close_gate = gate
    ready = asyncio.Event()
    owned: list[Any] = []

    async def owner() -> None:
        supervisor, source, duplicate, _scope = _build(tmp_path)
        owned.extend((supervisor, source, duplicate))
        await supervisor.start()
        receipt = await _session_join(supervisor)
        ready.set()
        await supervisor.abort(_request(), session_join=receipt)

    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    completion = asyncio.create_task(owner())
    await ready.wait()
    completion.cancel()
    await asyncio.sleep(0)
    assert not completion.done()
    assert owned[2].held
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await completion
    assert owned[2].held
    owned[1].release()
    owned[2].release()


async def test_stdin_close_timeout_is_bounded_and_keeps_profile_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _Process()
    process.stdin.close_gate = asyncio.Event()
    supervisor, source, duplicate, _scope = _build(tmp_path)
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    receipt = await _session_join(supervisor)
    release = asyncio.get_running_loop().call_later(0.5, process.stdin.close_gate.set)

    result = await supervisor.abort(_request(), session_join=receipt)

    release.cancel()
    assert not process.stdin.close_gate.is_set()
    assert not process.stdin.waited
    assert not supervisor._stdin_closed
    assert not await supervisor._close_stdin()
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    process.stdin.close_gate.set()
    source.release()
    duplicate.release()


async def test_cancelled_finish_observation_propagates_after_watcher_join(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _Process()
    supervisor, source, duplicate, _scope = _build(tmp_path)
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    receipt = await _session_join(supervisor)
    watcher = supervisor._watcher
    assert watcher is not None
    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_after_stdin_close() -> None:
        await process.stdin.waited_event.wait()
        await asyncio.sleep(0)
        owner.cancel()

    cancel = asyncio.create_task(cancel_after_stdin_close())
    with pytest.raises(asyncio.CancelledError):
        await supervisor.finish(_request("FINISH"), session_join=receipt)
    await cancel
    assert watcher.done()
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_cancelled_pending_start_failure_propagates_after_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launch_gate = asyncio.Event()
    launch_entered = asyncio.Event()

    async def spawn(*_args: Any, **_kwargs: Any) -> _Process:
        launch_entered.set()
        await launch_gate.wait()
        raise RuntimeError("launch failed")

    supervisor, source, duplicate, _scope = _build(tmp_path)
    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    launching = asyncio.create_task(supervisor.start())
    await launch_entered.wait()
    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_and_fail_launch() -> None:
        owner.cancel()
        await asyncio.sleep(0)
        launch_gate.set()

    cancellation = asyncio.create_task(cancel_and_fail_launch())
    with pytest.raises(asyncio.CancelledError):
        await supervisor.abort(_request())
    await cancellation
    with pytest.raises(RuntimeError, match="launch failed"):
        await launching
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
    receipt = await _session_join(supervisor)

    async def release_process() -> None:
        await asyncio.sleep(0.01)
        process.exit()

    release = asyncio.create_task(release_process())
    result = await supervisor.finish(_request("FINISH"), session_join=receipt)
    await release
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert supervisor._watcher is not None and supervisor._watcher.done()
    source.release()
    duplicate.release()


async def test_process_wait_helper_is_retained_until_the_child_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    receipt = await _session_join(supervisor)
    result = await supervisor.abort(_request("ABORT"), session_join=receipt)
    assert result.resolution is Resolution.UNRESOLVED
    assert supervisor._scope is not None
    object.__setattr__(supervisor._scope.settings, "kill_wait", 0.01)

    assert not await supervisor.wait_for_process_exit()
    waiter = supervisor._process_wait_task
    assert waiter is not None and not waiter.done() and not waiter.cancelled()
    with pytest.raises(TypeError, match="owner proof"):
        supervisor.release_after_proven_empty(object())
    assert duplicate.held

    process.exit()
    assert await supervisor.wait_for_process_exit()
    await asyncio.sleep(0)
    assert waiter.done() and not waiter.cancelled()
    assert process.wait_calls == 1
    with pytest.raises(TypeError, match="owner proof"):
        supervisor.release_after_proven_empty(object())
    assert duplicate.held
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
    assert not launching.done()
    assert duplicate.held

    async def release_launch() -> None:
        await asyncio.sleep(0)
        gate.set()

    release = asyncio.create_task(release_launch())
    result = await supervisor.abort(_request())
    await release
    await launching
    assert result.resolution is Resolution.UNRESOLVED
    receipt = await _session_join(supervisor)
    retried = await supervisor.abort(_request(), session_join=receipt)
    assert retried.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    assert cast(Any, supervisor._process) is process
    source.release()
    duplicate.release()


async def test_cancelled_pending_start_resolution_can_retry_with_join_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _Process()
    launch_gate = asyncio.Event()

    async def spawn(*_args: Any, **_kwargs: Any) -> _Process:
        await launch_gate.wait()
        return process

    monkeypatch.setattr(supervisor_module, "spawn_scoped", spawn)
    request = _request("ABORT")

    supervisor, source, duplicate, _scope = _build(tmp_path)
    launching = asyncio.create_task(supervisor.start())
    await asyncio.sleep(0)
    current = asyncio.current_task()
    assert current is not None

    async def cancel_owner() -> None:
        await asyncio.sleep(0)
        current.cancel()
        launch_gate.set()

    cancel = asyncio.create_task(cancel_owner())
    with pytest.raises(asyncio.CancelledError):
        await supervisor.abort(request)
    await launching
    await cancel
    receipt = await _session_join(supervisor)
    result = await supervisor.abort(request, session_join=receipt)
    assert result.resolution is Resolution.UNRESOLVED
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_foreign_task_cannot_trigger_scope_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    request = _request("FINISH")
    receipt = await _session_join(supervisor)

    async def foreign_resolution() -> Any:
        return await supervisor.finish(request, session_join=receipt)

    foreign = asyncio.create_task(foreign_resolution())
    with pytest.raises(RuntimeError, match="only the process supervisor owner task"):
        await foreign
    assert not process.stdin.closed
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_settled_resolution_is_idempotent_and_conflict_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope = _build(tmp_path)
    process = _Process()
    monkeypatch.setattr(
        supervisor_module, "spawn_scoped", lambda *_args, **_kwargs: _resolved(process)
    )
    await supervisor.start()
    receipt = await _session_join(supervisor)
    result = await supervisor.finish(_request("FINISH"), session_join=receipt)
    assert await supervisor.finish(_request("FINISH"), session_join=receipt) == result
    with pytest.raises(ValueError, match="another identity or kind"):
        await supervisor.abort(_request("ABORT"), session_join=receipt)
    assert duplicate.held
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
    result = await _abort(supervisor, _request())
    assert result.resolution is Resolution.UNRESOLVED
    assert process.stdin.closed and process.stdin.waited
    assert watcher.done()
    assert cast(Any, supervisor._process) is process
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_journaled_spawn_callback_retains_process_before_scope_join(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope, capsule, setup, journal = _build_journaled(tmp_path)
    process = _Process()

    async def join(_process: Any, _scope: ScopeLaunch) -> None:
        assert cast(Any, supervisor._process) is process
        assert supervisor._watcher is not None and not supervisor._watcher.done()

    _patch_journaled_launch(
        monkeypatch,
        supervisor=supervisor,
        capsule=capsule,
        setup=setup,
        process=process,
        join=join,
    )
    streams = await supervisor.start()
    assert type(streams) is AppServerStreams
    assert journal.record is not None and len(journal.record.events) == 1
    assert journal.event is not None and journal.event.event_kind == "OBSERVED"
    process.exit()
    request = ScopeResolutionRequest("request.journal", "result.journal", "ABORT")
    result = await _abort(supervisor, request)
    assert result.resolution is Resolution.UNRESOLVED
    assert supervisor._watcher is not None and supervisor._watcher.done()
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_observed_append_failure_retains_spawned_process_and_joins_watcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope, capsule, setup, journal = _build_journaled(tmp_path)
    process = _Process()
    journal.fail_append = True
    joined: list[Any] = []

    async def join(_process: Any, _scope: ScopeLaunch) -> None:
        assert cast(Any, supervisor._process) is process

    async def kill(process_arg: Any, _timeout: float) -> None:
        joined.append(process_arg)
        process.exit()

    monkeypatch.setattr(process_use_launch_module, "_kill_spawned_group", kill)
    _patch_journaled_launch(
        monkeypatch,
        supervisor=supervisor,
        capsule=capsule,
        setup=setup,
        process=process,
        join=join,
    )
    with pytest.raises(LaunchBoundaryUnavailableError, match="observation remains unresolved"):
        await supervisor.start()
    assert joined == [process]
    request = ScopeResolutionRequest("request.journal", "result.journal", "ABORT")
    result = await _abort(supervisor, request)
    assert result.resolution is Resolution.UNRESOLVED
    assert cast(Any, supervisor._process) is process
    assert supervisor._watcher is not None and supervisor._watcher.done()
    assert duplicate.held
    source.release()
    duplicate.release()


async def test_journaled_launch_cancellation_retains_process_and_joins_watcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, source, duplicate, _scope, capsule, setup, _journal = _build_journaled(tmp_path)
    process = _Process()
    joining = asyncio.Event()
    killed: list[Any] = []

    async def join(_process: Any, _scope: ScopeLaunch) -> None:
        joining.set()
        await asyncio.Future()

    async def kill(process_arg: Any, _timeout: float) -> None:
        killed.append(process_arg)
        process.exit()

    monkeypatch.setattr(process_use_launch_module, "_kill_spawned_group", kill)
    _patch_journaled_launch(
        monkeypatch,
        supervisor=supervisor,
        capsule=capsule,
        setup=setup,
        process=process,
        join=join,
    )
    start_call = asyncio.create_task(supervisor.start())
    await joining.wait()
    assert cast(Any, supervisor._process) is process
    watcher = supervisor._watcher
    assert watcher is not None and not watcher.done()
    assert supervisor._start_task is not None
    supervisor._start_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await start_call
    assert killed == [process]
    request = ScopeResolutionRequest("request.journal", "result.journal", "ABORT")
    result = await _abort(supervisor, request)
    assert result.resolution is Resolution.UNRESOLVED
    assert watcher.done()
    assert cast(Any, supervisor._process) is process
    assert duplicate.held
    source.release()
    duplicate.release()


@pytest.mark.parametrize("use_injected_spawn", [False, True])
async def test_spawn_retention_callback_failure_runs_process_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    use_injected_spawn: bool,
) -> None:
    supervisor, source, duplicate, _scope, capsule, setup, _journal = _build_journaled(tmp_path)
    process = _Process()
    killed: list[Any] = []
    original_retain = supervisor._retain_process

    def retain_then_fail(process_arg: Any) -> None:
        original_retain(process_arg)
        raise RuntimeError("simulated owner retention failure")

    async def injected_spawn(*_args: Any, **_kwargs: Any) -> _Process:
        return process

    async def cleanup(process_arg: Any, _timeout: float) -> None:
        killed.append(process_arg)
        process.exit()

    monkeypatch.setattr(supervisor, "_retain_process", retain_then_fail)
    monkeypatch.setattr(process_use_launch_module, "_kill_spawned_group", cleanup)
    _patch_journaled_launch(
        monkeypatch,
        supervisor=supervisor,
        capsule=capsule,
        setup=setup,
        process=process,
        join=lambda *_args: pytest.fail("failed retention must precede scope join"),
        spawn=injected_spawn if use_injected_spawn else None,
    )
    with pytest.raises(LaunchBoundaryUnavailableError) as error:
        await supervisor.start()
    assert error.value.contained is False
    assert killed == [process]
    request = ScopeResolutionRequest("request.journal", "result.journal", "ABORT")
    result = await _abort(supervisor, request)
    assert result.resolution is Resolution.UNRESOLVED
    assert cast(Any, supervisor._process) is process
    assert supervisor._watcher is not None and supervisor._watcher.done()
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
    result = await _finish(supervisor, request)
    assert result.resolution is Resolution.UNRESOLVED
    assert await _finish(supervisor, request) == result
    with pytest.raises(ValueError, match="another identity or kind"):
        await _abort(supervisor, _request("ABORT"))
    assert duplicate.held
    source.release()
    duplicate.release()
