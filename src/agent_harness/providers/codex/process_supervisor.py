"""Parent-owned lifecycle supervision for one journaled Codex scope."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import cast

from agent_harness.providers.codex.client import AppServerStreams, LaunchSpec
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    ProfileLockDuplicate,
    ScopeLaunch,
    spawn_scoped,
    stop_unit_and_prove_empty,
)
from agent_harness.providers.codex.process_use import ProcessUseUnitIdentity
from agent_harness.providers.codex.process_use_launch import ProcessUseLaunchContext
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2


class Resolution(Enum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"


@dataclass(frozen=True)
class LifecycleResult:
    resolution: Resolution
    returncode: int | None = None
    reason: str = ""


class ProcessScopeSupervisor:
    """Retain process and cleanup authority in the parent; lend only wrapped stdio."""

    def __init__(self, launch_spec: LaunchSpec) -> None:
        self._launch_spec = launch_spec
        self._scope: ScopeLaunch | None = None
        self._lock: ProfileLockDuplicate | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._streams: AppServerStreams | None = None
        self._watcher: asyncio.Task[int] | None = None
        self._completion: asyncio.Task[LifecycleResult] | None = None
        self._started = False
        self._stdin_closed = False

    async def start(self) -> AppServerStreams:
        """Run the journaled scope launch and return only protocol stream capabilities."""
        if self._started:
            raise RuntimeError("process supervisor is one-shot")
        self._started = True
        scope = self._validated_scope()
        self._scope = scope
        self._lock = cast(ProfileLockDuplicate, scope.lock)
        process = await spawn_scoped(
            scope, self._launch_spec.argv, self._launch_spec.env, self._launch_spec.cwd
        )
        self._process = process
        self._watcher = asyncio.create_task(
            self._watch_process(process), name="codex-scope-process-watcher"
        )
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise LaunchBoundaryUnavailableError("scoped process did not provide all stdio pipes")
        self._streams = AppServerStreams.from_asyncio_streams(
            process.stdin, process.stdout, process.stderr
        )
        return self._streams

    async def finish(self, *, session_joined: bool) -> LifecycleResult:
        """Resolve after the external session has closed and joined its private tasks."""
        return await self._complete("FINISH", session_joined=session_joined)

    async def abort(self, *, session_joined: bool) -> LifecycleResult:
        """Stop the exact scope after the external session has closed and joined."""
        return await self._complete("ABORT", session_joined=session_joined)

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

    async def _complete(self, kind: str, *, session_joined: bool) -> LifecycleResult:
        if session_joined is not True:
            raise ValueError("external session tasks must be joined before parent cleanup")
        if self._completion is None:
            if self._scope is None or self._lock is None:
                raise RuntimeError("process supervisor has not started")
            self._completion = asyncio.create_task(
                self._resolve(kind), name="codex-scope-parent-cleanup"
            )
        task = self._completion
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
        process = self._process
        stdin_released = await self._close_stdin()

        if kind == "FINISH" and self._watcher is not None:
            try:
                async with asyncio.timeout(self._scope.settings.command_timeout):
                    await asyncio.shield(self._watcher)
            except TimeoutError:
                pass
            except BaseException:
                return LifecycleResult(Resolution.UNRESOLVED, reason="process watcher did not join")

        try:
            empty = await stop_unit_and_prove_empty(self._scope.settings, self._scope.unit_full)
        except BaseException:
            empty = False
        if empty is not True:
            return LifecycleResult(Resolution.UNRESOLVED, reason="exact scope emptiness is unknown")

        if self._watcher is not None and not self._watcher.done():
            try:
                async with asyncio.timeout(self._scope.settings.stop_timeout):
                    await asyncio.shield(self._watcher)
            except TimeoutError:
                return LifecycleResult(Resolution.UNRESOLVED, reason="process watcher did not join")
            except BaseException:
                return LifecycleResult(Resolution.UNRESOLVED, reason="process watcher did not join")
        if process is not None:
            try:
                # Process.wait() joins the asyncio subprocess transport and its pipe endpoints.
                async with asyncio.timeout(self._scope.settings.stop_timeout):
                    returncode = await process.wait()
            except BaseException:
                return LifecycleResult(
                    Resolution.UNRESOLVED, reason="process pipes did not release"
                )
        else:
            returncode = None
        if not stdin_released:
            return LifecycleResult(Resolution.UNRESOLVED, reason="stdin release is unproven")

        try:
            self._lock.release()
        except BaseException:
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="profile-lock duplicate release failed"
            )
        if self._lock.held:
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="profile-lock duplicate remains held"
            )
        return LifecycleResult(Resolution.RESOLVED, returncode=returncode)


__all__ = ["LifecycleResult", "ProcessScopeSupervisor", "Resolution"]
