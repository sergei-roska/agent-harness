"""Parent-owned lifecycle supervision for one journaled Codex scope."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from enum import Enum
from typing import cast

from agent_harness.providers.codex.client import AppServerStreams, LaunchSpec
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    ProfileLockDuplicate,
    ScopeLaunch,
    spawn_scoped,
)
from agent_harness.providers.codex.process_use import ProcessUseUnitIdentity
from agent_harness.providers.codex.process_use_launch import ProcessUseLaunchContext
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2

_IDENTITY = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")


def _require_identity(value: object) -> str:
    if type(value) is not str or len(value) > 64 or not _IDENTITY.fullmatch(value):
        raise ValueError("scope resolution identity is invalid")
    return value


class Resolution(Enum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True)
class LifecycleResult:
    resolution: Resolution
    returncode: int | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ScopeResolutionRequest:
    """Provider-layer identity only; this value carries no cleanup or session-join authority."""

    request_id: str
    result_id: str
    resolution: str

    def __post_init__(self) -> None:
        _require_identity(self.request_id)
        _require_identity(self.result_id)
        if type(self.resolution) is not str or self.resolution not in ("FINISH", "ABORT"):
            raise ValueError("scope resolution kind is invalid")


class ProcessScopeSupervisor:
    """Retain process and lock; lend wrapped stdio and fail closed without cleanup authority."""

    def __init__(self, launch_spec: LaunchSpec, *, request_id: str, result_id: str) -> None:
        self._launch_spec = launch_spec
        self._request_id = _require_identity(request_id)
        self._result_id = _require_identity(result_id)
        self._scope: ScopeLaunch | None = None
        self._lock: ProfileLockDuplicate | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._streams: AppServerStreams | None = None
        self._watcher: asyncio.Task[int] | None = None
        self._start_task: asyncio.Task[AppServerStreams] | None = None
        self._completion: asyncio.Task[LifecycleResult] | None = None
        self._resolution_request: ScopeResolutionRequest | None = None
        self._start_called = False
        self._stdin_closed = False

    async def start(self) -> AppServerStreams:
        """Run the journaled scope launch and return only protocol stream capabilities."""
        if self._start_task is None:
            if self._start_called:
                raise RuntimeError("process supervisor is one-shot")
            self._start_called = True
            self._start_task = asyncio.create_task(self._start_once(), name="codex-scope-launch")
        return await self._await_start()

    async def _await_start(self) -> AppServerStreams:
        assert self._start_task is not None
        task = self._start_task
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        result = task.result()
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def _start_once(self) -> AppServerStreams:
        scope = self._validated_scope()
        self._scope = scope
        self._lock = cast(ProfileLockDuplicate, scope.lock)
        process = await spawn_scoped(
            scope,
            self._launch_spec.argv,
            self._launch_spec.env,
            self._launch_spec.cwd,
            _on_spawn=self._retain_process,
        )
        if self._process is None:
            self._retain_process(process)
        elif self._process is not process:
            raise LaunchBoundaryUnavailableError("spawn result differs from retained process")
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise LaunchBoundaryUnavailableError("scoped process did not provide all stdio pipes")
        self._streams = AppServerStreams.from_asyncio_streams(
            process.stdin, process.stdout, process.stderr
        )
        return self._streams

    def _retain_process(self, process: asyncio.subprocess.Process) -> None:
        if self._process is not None:
            raise RuntimeError("scope supervisor received more than one Process")
        self._process = process
        self._watcher = asyncio.create_task(
            self._watch_process(process), name="codex-scope-process-watcher"
        )

    async def finish(self, request: ScopeResolutionRequest) -> LifecycleResult:
        """Handle the owner's request; the owner port must enforce prior adapter session join."""
        return await self._complete(request)

    async def abort(self, request: ScopeResolutionRequest) -> LifecycleResult:
        """Handle the owner's request; the owner port must enforce prior adapter session join."""
        return await self._complete(request)

    def _validated_scope(self) -> ScopeLaunch:
        scope = self._launch_spec.scope
        if type(scope) is not ScopeLaunch:
            raise LaunchBoundaryUnavailableError("an exact scoped launch is required")
        lock = scope.lock
        context = scope.process_use_context
        if type(lock) is not ProfileLockDuplicate or not lock.held:
            raise LaunchBoundaryUnavailableError(
                "a parent-owned profile-lock duplicate is required"
            )
        if type(context) is not ProcessUseLaunchContext:
            raise LaunchBoundaryUnavailableError("a journaled process-use context is required")
        if (
            type(context.identity) is not ProcessUseUnitIdentity
            or type(context.capsule) is not RecoveryCapsuleV2
            or not callable(getattr(context.journal, "create_process_use_intent", None))
            or not callable(getattr(context.journal, "append_process_use_event", None))
            or not callable(getattr(context.journal, "get_process_use", None))
        ):
            raise LaunchBoundaryUnavailableError("journaled process-use context pins are invalid")
        if (
            scope.launch_id != context.identity.launch_token
            or scope.unit_full != context.identity.unit_name
        ):
            raise LaunchBoundaryUnavailableError("scope launch token differs from journal context")
        if not any(item.profile_id == lock.profile_id for item in context.capsule.profiles):
            raise LaunchBoundaryUnavailableError("scope profile is absent from the journal capsule")
        try:
            lock.revalidate()
        except (OSError, ValueError) as error:
            raise LaunchBoundaryUnavailableError(
                "parent-owned profile lock is not valid"
            ) from error
        return scope

    async def _complete(self, request: ScopeResolutionRequest) -> LifecycleResult:
        if type(request) is not ScopeResolutionRequest:
            raise TypeError("scope cleanup requires an exact provider-layer resolution request")
        if request.request_id != self._request_id or request.result_id != self._result_id:
            raise ValueError("scope resolution request does not match this launch result")
        if self._completion is None:
            if self._start_task is None:
                raise RuntimeError("process supervisor has not started")
            self._resolution_request = request
            self._completion = asyncio.create_task(
                self._resolve_after_start(request), name="codex-scope-parent-cleanup"
            )
        elif request != self._resolution_request:
            raise ValueError("scope resolution was already requested with another identity or kind")
        task = self._completion
        result = await self._await_completion(task)
        return result

    async def _await_completion(self, task: asyncio.Task[LifecycleResult]) -> LifecycleResult:
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        result = task.result()
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def _resolve_after_start(self, request: ScopeResolutionRequest) -> LifecycleResult:
        start_task = self._start_task
        if start_task is None:
            return LifecycleResult(Resolution.UNRESOLVED, reason="scoped launch was not started")
        while not start_task.done():
            try:
                await asyncio.shield(start_task)
            except asyncio.CancelledError:
                if start_task.done():
                    break
            except BaseException:
                if start_task.done():
                    break
                raise
        try:
            start_task.result()
        except BaseException:
            await self._close_stdin()
            await self._cancel_join_watcher()
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="scoped launch did not settle successfully"
            )
        if self._scope is None or self._lock is None:
            await self._cancel_join_watcher()
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="scoped launch pins are unavailable"
            )
        return await self._resolve(request.resolution)

    async def _close_stdin(self) -> bool:
        process = self._process
        if process is None or process.stdin is None:
            return process is None
        if self._stdin_closed:
            return True
        try:
            process.stdin.close()
            self._stdin_closed = True
            assert self._scope is not None
            async with asyncio.timeout(self._scope.settings.command_timeout):
                await process.stdin.wait_closed()
            return True
        except (OSError, RuntimeError, TimeoutError, asyncio.CancelledError):
            return False

    @staticmethod
    async def _watch_process(process: asyncio.subprocess.Process) -> int:
        """Observe child exit without waiting for pipe transports to reach EOF."""
        while True:
            returncode = process.returncode
            if returncode is not None:
                return returncode
            await asyncio.sleep(0.01)

    async def _resolve(self, kind: str) -> LifecycleResult:
        assert self._scope is not None and self._lock is not None
        stdin_released = await self._close_stdin()

        if kind == "FINISH" and self._watcher is not None:
            try:
                async with asyncio.timeout(self._scope.settings.command_timeout):
                    await asyncio.shield(self._watcher)
            except TimeoutError:
                await self._cancel_join_watcher()
                return LifecycleResult(
                    Resolution.UNRESOLVED, reason="process exit was not observed before the bound"
                )
            except BaseException:
                await self._cancel_join_watcher()
                return LifecycleResult(Resolution.UNRESOLVED, reason="process watcher did not join")
        await self._cancel_join_watcher()
        if not stdin_released:
            return LifecycleResult(Resolution.UNRESOLVED, reason="stdin release is unproven")
        return LifecycleResult(
            Resolution.UNRESOLVED,
            reason="accepted exact-unit cleanup and fresh emptiness evidence are unavailable",
        )

    async def _cancel_join_watcher(self) -> None:
        watcher = self._watcher
        if watcher is None or watcher.done():
            return
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass


__all__ = ["LifecycleResult", "ProcessScopeSupervisor", "Resolution", "ScopeResolutionRequest"]
