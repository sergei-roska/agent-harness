"""Parent-owned lifecycle supervision for one journaled Codex scope."""

from __future__ import annotations

import asyncio
import re
import weakref
from dataclasses import dataclass
from enum import Enum
from typing import Literal, TypeVar, cast

from agent_harness.providers.codex.client import (
    AppServerStreams,
    ExternalAppServerJoinReceipt,
    LaunchSpec,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.jsonrpc import DEFAULT_MAX_LINE_BYTES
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
_TaskResult = TypeVar("_TaskResult")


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
    resolution: Literal["FINISH", "ABORT"]

    def __post_init__(self) -> None:
        _require_identity(self.request_id)
        _require_identity(self.result_id)
        if type(self.resolution) is not str or self.resolution not in ("FINISH", "ABORT"):
            raise ValueError("scope resolution kind is invalid")


class _ScopeProofReleaseTicket:
    __slots__ = ("__weakref__",)


_SCOPE_PROOF_RELEASE_TICKETS: weakref.WeakKeyDictionary[
    _ScopeProofReleaseTicket,
    tuple[ProcessScopeSupervisor, ScopeResolutionRequest, ExternalAppServerJoinReceipt],
] = weakref.WeakKeyDictionary()


def _issue_scope_proof_release_ticket(
    supervisor: ProcessScopeSupervisor,
    request: ScopeResolutionRequest,
    session_join: ExternalAppServerJoinReceipt,
    proof: object,
) -> object:
    """Issue a one-use descriptor-release ticket after owner-side empty-scope proof."""
    if (
        type(request) is not ScopeResolutionRequest
        or type(session_join) is not ExternalAppServerJoinReceipt
    ):
        raise TypeError("scope release requires exact resolution and join evidence")
    if asyncio.current_task() is not supervisor._owner_task:
        raise RuntimeError("scope release ticket must be issued by the supervisor owner task")
    streams = supervisor._streams
    if streams is None or not external_session_join_receipt_matches(streams, session_join):
        raise ValueError("scope release ticket requires the exact joined streams")
    if request != supervisor._resolution_request or session_join is not supervisor._resolution_join:
        raise ValueError("scope release ticket differs from the settled supervisor request")
    if supervisor._resolution_result is None:
        raise ValueError("scope supervisor work has not settled")
    from agent_harness.runtime.product_owner_operation import (
        _is_owner_verified_scope_empty,
    )
    from agent_harness.runtime.product_process_use_requests import (
        ProcessUseResolutionRequest,
    )

    owner_request = ProcessUseResolutionRequest(
        request_id=request.request_id,
        result_id=request.result_id,
        resolution=request.resolution,
    )
    if not _is_owner_verified_scope_empty(proof, supervisor, owner_request, session_join):
        raise ValueError("scope descriptor release lacks coordinator-owned empty proof")
    ticket = _ScopeProofReleaseTicket()
    _SCOPE_PROOF_RELEASE_TICKETS[ticket] = (supervisor, request, session_join)
    return ticket


class ProcessScopeSupervisor:
    """Retain process and lock; lend wrapped stdio and fail closed without cleanup authority."""

    def __init__(
        self,
        launch_spec: LaunchSpec,
        *,
        request_id: str,
        result_id: str,
        max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
    ) -> None:
        if type(max_line_bytes) is not int or max_line_bytes < 1:
            raise ValueError("max_line_bytes must be a positive integer")
        self._launch_spec = launch_spec
        self._max_line_bytes = max_line_bytes
        self._request_id = _require_identity(request_id)
        self._result_id = _require_identity(result_id)
        self._scope: ScopeLaunch | None = None
        self._lock: ProfileLockDuplicate | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._stdout_reader: asyncio.StreamReader | None = None
        self._stderr_reader: asyncio.StreamReader | None = None
        self._streams: AppServerStreams | None = None
        self._watcher: asyncio.Task[int] | None = None
        self._start_task: asyncio.Task[AppServerStreams] | None = None
        owner = asyncio.current_task()
        self._owner_task = cast(asyncio.Task[object] | None, owner)
        self._resolution_request: ScopeResolutionRequest | None = None
        self._resolution_join: ExternalAppServerJoinReceipt | None = None
        self._resolution_result: LifecycleResult | None = None
        self._start_called = False
        self._stdin_close_requested = False
        self._stdin_closed = False
        self._stdin_close_failed = False
        self._cancellation_seen = False
        self._process_exited = False
        self._process_waited = False
        self._process_wait_task: asyncio.Task[int] | None = None
        self._stdout_finalize_task: asyncio.Task[None] | None = None
        self._stderr_finalize_task: asyncio.Task[None] | None = None
        self._output_endpoints_finalized = False

    async def start(self) -> AppServerStreams:
        """Run the journaled scope launch and return only protocol stream capabilities."""
        if self._start_task is None:
            if self._start_called:
                raise RuntimeError("process supervisor is one-shot")
            self._start_called = True
            if self._owner_task is None:
                owner = asyncio.current_task()
                if owner is None:
                    raise RuntimeError("process supervisor requires an owning asyncio task")
                self._owner_task = cast(asyncio.Task[object], owner)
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
            # The client reads these streams directly; without the configured limit asyncio
            # caps a line at 64 KiB and a large tool-result notification fails the session.
            limit=self._max_line_bytes,
            _on_spawn=self._retain_process,
        )
        if self._process is None:
            self._retain_process(process)
        elif self._process is not process:
            raise LaunchBoundaryUnavailableError("spawn result differs from retained process")
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise LaunchBoundaryUnavailableError("scoped process did not provide all stdio pipes")
        self._stdout_reader = process.stdout
        self._stderr_reader = process.stderr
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

    async def finish(
        self,
        request: ScopeResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> LifecycleResult:
        """Resolve only after the exact external protocol session has joined."""
        return await self._complete(request, session_join=session_join)

    async def abort(
        self,
        request: ScopeResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> LifecycleResult:
        """Resolve only after the exact external protocol session has joined."""
        return await self._complete(request, session_join=session_join)

    async def wait_for_process_exit(self) -> bool:
        """Wait for the retained subprocess itself after exact-unit cleanup was requested."""
        if asyncio.current_task() is not self._owner_task:
            raise RuntimeError("only the process supervisor owner task may wait for its process")
        process = self._process
        scope = self._scope
        if (
            process is None
            or scope is None
            or self._resolution_request is None
            or self._resolution_join is None
            or self._resolution_result is None
            or self._watcher is None
            or not self._watcher.done()
        ):
            return False
        if self._process_waited:
            return process.returncode is not None
        waiter = self._process_wait_task
        if waiter is None:
            waiter = asyncio.create_task(process.wait(), name="codex-scope-process-wait")
            self._process_wait_task = waiter
        if process.returncode is not None:
            self._process_exited = True
            if waiter.done():
                try:
                    waiter.result()
                except BaseException:
                    return False
                self._process_waited = True
            return True
        deadline = asyncio.get_running_loop().time() + scope.settings.kill_wait
        while not waiter.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                self._process_exited = process.returncode is not None
                return self._process_exited
            done, _ = await asyncio.wait((waiter,), timeout=remaining)
            if not done:
                self._process_exited = process.returncode is not None
                return self._process_exited
        try:
            waiter.result()
        except BaseException:
            return False
        self._process_waited = process.returncode is not None
        self._process_exited = self._process_waited
        return self._process_waited

    async def close_output_endpoints_after_proven_empty(self, ticket: object) -> bool:
        """Close and drain both parent-owned output pipes under an empty-scope ticket."""
        if asyncio.current_task() is not self._owner_task:
            raise RuntimeError("only the process supervisor owner task may close its output")
        facts = self._require_proof_release_ticket(ticket)
        if facts[0] is not self:
            raise ValueError("scope release ticket belongs to another supervisor")
        if self._output_endpoints_finalized:
            return True
        if not self._process_exited or self._process_wait_task is None:
            return False
        stdout = self._stdout_reader
        stderr = self._stderr_reader
        scope = self._scope
        process = self._process
        if stdout is None or stderr is None or scope is None or process is None:
            return False
        if self._stdout_finalize_task is None:
            self._stdout_finalize_task = asyncio.create_task(
                self._close_and_discard_output(stdout), name="codex-scope-stdout-finalize"
            )
        if self._stderr_finalize_task is None:
            self._stderr_finalize_task = asyncio.create_task(
                self._close_and_discard_output(stderr), name="codex-scope-stderr-finalize"
            )
        tasks = (
            self._stdout_finalize_task,
            self._stderr_finalize_task,
            self._process_wait_task,
        )
        deadline = asyncio.get_running_loop().time() + scope.settings.kill_wait
        while any(not task.done() for task in tasks):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            done, _ = await asyncio.wait(tasks, timeout=remaining)
            if not done:
                return False
        try:
            for task in tasks:
                task.result()
        except BaseException:
            return False
        self._process_waited = process.returncode is not None
        if not self._process_waited:
            return False
        self._output_endpoints_finalized = True
        return True

    @staticmethod
    async def _close_and_discard_output(reader: asyncio.StreamReader) -> None:
        while await reader.read(64 * 1024):
            pass
        if not reader.at_eof():
            raise RuntimeError("retained subprocess output did not reach EOF")
        transport = getattr(reader, "_transport", None)
        close = getattr(transport, "close", None)
        if not callable(close):
            raise RuntimeError("retained subprocess output has no closeable transport")
        close()

    def _require_proof_release_ticket(
        self, ticket: object
    ) -> tuple[ProcessScopeSupervisor, ScopeResolutionRequest, ExternalAppServerJoinReceipt]:
        if type(ticket) is not _ScopeProofReleaseTicket:
            raise TypeError("scope descriptor release requires owner proof authority")
        facts = _SCOPE_PROOF_RELEASE_TICKETS.get(ticket)
        if facts is None or facts[0] is not self:
            raise ValueError("scope release ticket is unknown, stale, or already used")
        if facts[1] != self._resolution_request or facts[2] is not self._resolution_join:
            raise ValueError("scope release ticket differs from the retained resolution")
        return facts

    def release_after_proven_empty(self, ticket: object) -> None:
        """Release the parent profile-lock duplicate after endpoint finalization."""
        if asyncio.current_task() is not self._owner_task:
            raise RuntimeError("only the process supervisor owner task may release its scope")
        self._require_proof_release_ticket(ticket)
        if (
            not self._process_waited
            or self._process_wait_task is None
            or not self._process_wait_task.done()
        ):
            raise ValueError("retained subprocess has not exited")
        if not self._output_endpoints_finalized:
            raise ValueError("retained subprocess output endpoints have not finalized")
        _SCOPE_PROOF_RELEASE_TICKETS.pop(cast(_ScopeProofReleaseTicket, ticket), None)
        lock = self._lock
        if lock is not None:
            lock.release()
            if lock.held:
                raise ValueError("supervisor profile-lock duplicate did not release")
            self._lock = None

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

    async def _complete(
        self,
        request: ScopeResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt | None,
    ) -> LifecycleResult:
        if type(request) is not ScopeResolutionRequest:
            raise TypeError("scope cleanup requires an exact provider-layer resolution request")
        if request.request_id != self._request_id or request.result_id != self._result_id:
            raise ValueError("scope resolution request does not match this launch result")
        if asyncio.current_task() is not self._owner_task:
            raise RuntimeError("only the process supervisor owner task may resolve its scope")
        if self._resolution_result is not None:
            if request != self._resolution_request or session_join is not self._resolution_join:
                raise ValueError(
                    "scope resolution was already settled with another identity or kind"
                )
            return self._resolution_result
        streams = self._streams
        if streams is None:
            if session_join is not None:
                raise ValueError("session join receipt was supplied without launched streams")
        elif type(session_join) is not ExternalAppServerJoinReceipt or not (
            external_session_join_receipt_matches(streams, session_join)
        ):
            raise ValueError("exact session join receipt is required for the launched streams")
        if self._start_task is None:
            raise RuntimeError("process supervisor has not started")
        if self._resolution_request is not None and (
            request != self._resolution_request or session_join is not self._resolution_join
        ):
            raise ValueError("scope resolution was already requested with another identity or kind")
        self._resolution_request = request
        self._resolution_join = session_join
        try:
            result = await self._resolve_after_start(request)
        except asyncio.CancelledError:
            self._resolution_request = None
            self._resolution_join = None
            raise
        if result.reason == "external session join is unproven":
            self._resolution_request = None
            self._resolution_join = None
            if self._take_deferred_cancellation():
                raise asyncio.CancelledError
            return result
        self._resolution_result = result
        if self._take_deferred_cancellation():
            raise asyncio.CancelledError
        return result

    def _defer_current_cancellation(self) -> None:
        self._cancellation_seen = True
        current = asyncio.current_task()
        if current is not None:
            current.uncancel()

    def _take_deferred_cancellation(self) -> bool:
        cancelled = self._cancellation_seen
        self._cancellation_seen = False
        return cancelled

    async def _resolve_after_start(self, request: ScopeResolutionRequest) -> LifecycleResult:
        start_task = self._start_task
        if start_task is None:
            return LifecycleResult(Resolution.UNRESOLVED, reason="scoped launch was not started")
        cancelled = False
        while not start_task.done():
            try:
                await asyncio.shield(start_task)
            except asyncio.CancelledError:
                if start_task.done():
                    current = asyncio.current_task()
                    if current is not None and current.cancelling():
                        self._defer_current_cancellation()
                        cancelled = True
                    break
                self._defer_current_cancellation()
                cancelled = True
            except BaseException:
                if start_task.done():
                    break
                raise
        try:
            start_task.result()
        except BaseException:
            await self._close_stdin()
            await self._cancel_join_watcher()
            if cancelled:
                return LifecycleResult(
                    Resolution.UNRESOLVED,
                    reason="scoped launch did not settle successfully after cancellation",
                )
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="scoped launch did not settle successfully"
            )
        streams = self._streams
        session_join = self._resolution_join
        if streams is not None and (
            session_join is None or not external_session_join_receipt_matches(streams, session_join)
        ):
            await self._cancel_join_watcher()
            return LifecycleResult(
                Resolution.UNRESOLVED, reason="external session join is unproven"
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
        if self._stdin_close_failed:
            return False
        try:
            if not self._stdin_close_requested:
                process.stdin.close()
                self._stdin_close_requested = True
            assert self._scope is not None
            waiter = asyncio.create_task(
                process.stdin.wait_closed(), name="codex-scope-stdin-close-wait"
            )
        except (OSError, RuntimeError):
            self._stdin_close_failed = True
            return False
        deadline = asyncio.get_running_loop().time() + self._scope.settings.command_timeout
        while not waiter.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                await self._cancel_and_join(waiter)
                self._stdin_close_failed = True
                return False
            try:
                done, _ = await asyncio.wait((waiter,), timeout=remaining)
            except asyncio.CancelledError:
                self._defer_current_cancellation()
                continue
            if not done:
                await self._cancel_and_join(waiter)
                self._stdin_close_failed = True
                return False
        try:
            waiter.result()
        except (OSError, RuntimeError, TimeoutError, asyncio.CancelledError):
            self._stdin_close_failed = True
            return False
        self._stdin_closed = True
        return True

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
            watcher = self._watcher
            deadline = asyncio.get_running_loop().time() + self._scope.settings.command_timeout
            while not watcher.done():
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    await self._cancel_join_watcher()
                    return LifecycleResult(
                        Resolution.UNRESOLVED,
                        reason="process exit was not observed before the bound",
                    )
                try:
                    done, _ = await asyncio.wait((watcher,), timeout=remaining)
                except asyncio.CancelledError:
                    self._defer_current_cancellation()
                    await self._cancel_join_watcher()
                    return LifecycleResult(
                        Resolution.UNRESOLVED,
                        reason="process exit observation was cancelled",
                    )
                if not done:
                    await self._cancel_join_watcher()
                    return LifecycleResult(
                        Resolution.UNRESOLVED,
                        reason="process exit was not observed before the bound",
                    )
            try:
                watcher.result()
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
        if watcher is None:
            return
        await self._cancel_and_join(watcher)

    async def _cancel_and_join(self, task: asyncio.Task[_TaskResult]) -> None:
        if not task.done():
            task.cancel()
        while not task.done():
            try:
                await asyncio.wait((task,), return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                self._defer_current_cancellation()
        try:
            task.result()
        except BaseException:
            pass


__all__ = ["LifecycleResult", "ProcessScopeSupervisor", "Resolution", "ScopeResolutionRequest"]
