"""Inline owner-task pump for one adapter or quota-observer child."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Literal, TypeVar, cast

from agent_harness.providers.codex.client import (
    ExternalAppServerJoinReceipt,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.runtime.product_process_use_requests import (
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)

_MAX_PENDING_REQUESTS = 16
ProcessUseKind = Literal["TASK", "QUOTA"]
LaunchRequest = TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest
LaunchHandler = Callable[[LaunchRequest, ProfileLock], Awaitable[ProcessUseLaunchPlacement]]
ResolutionHandler = Callable[
    [ProcessUseResolutionRequest, ExternalAppServerJoinReceipt],
    Awaitable[ProcessUseTerminalReply | None],
]
_T = TypeVar("_T")


class ProductProcessUsePumpError(Exception):
    """A child request violated the pump protocol or could not be routed safely."""


class ProductProcessUsePumpUnresolved(ProductProcessUsePumpError):
    """A process-use placement has no correlated terminal resolution evidence."""


class ProductProcessUseRequestRejected(ProductProcessUsePumpError):
    """A request failed owner preflight before any external process-use action."""


class ProductProcessUseRequestCancelled(asyncio.CancelledError):
    """Owner cancellation arrived before launch routing entered an external handler."""


@dataclass(frozen=True, slots=True)
class _LaunchMessage:
    request: LaunchRequest
    lock_source: ProfileLock
    reply: asyncio.Future[ProcessUseLaunchPlacement]


@dataclass(frozen=True, slots=True)
class _ResolutionMessage:
    request: ProcessUseResolutionRequest
    session_join: ExternalAppServerJoinReceipt
    reply: asyncio.Future[ProcessUseTerminalReply]


_Message = _LaunchMessage | _ResolutionMessage


class _ChildRequestChannel:
    """Data-only request endpoint for one child; it holds no owner callback or binding."""

    __slots__ = (
        "_queue",
        "_request_kind",
        "_child_task",
        "_launch_seen",
        "_placement",
        "_resolution_seen",
    )

    def __init__(self, queue: asyncio.Queue[_Message], request_kind: ProcessUseKind) -> None:
        self._queue = queue
        self._request_kind = request_kind
        self._child_task: asyncio.Task[Any] | None = None
        self._launch_seen = False
        self._placement: ProcessUseLaunchPlacement | None = None
        self._resolution_seen = False

    def _bind_child(self, task: asyncio.Task[Any] | None) -> None:
        self._child_task = task

    async def request_launch(
        self,
        request: LaunchRequest,
        *,
        lock_source: ProfileLock,
    ) -> ProcessUseLaunchPlacement:
        self._require_child_task()
        expected_type = (
            TaskProcessUseLaunchRequest
            if self._request_kind == "TASK"
            else QuotaProcessUseLaunchRequest
        )
        if type(request) is not expected_type:
            raise ProductProcessUsePumpError("launch request kind does not match this child")
        if self._launch_seen or self._placement is not None:
            raise ProductProcessUsePumpError("child submitted a duplicate or conflicting launch")
        self._launch_seen = True
        reply: asyncio.Future[ProcessUseLaunchPlacement] = (
            asyncio.get_running_loop().create_future()
        )
        await self._queue.put(_LaunchMessage(request, lock_source, reply))
        placement = await reply
        self._placement = placement
        return placement

    async def request_resolution(
        self,
        request: ProcessUseResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt,
    ) -> ProcessUseTerminalReply:
        self._require_child_task()
        if type(request) is not ProcessUseResolutionRequest:
            raise ProductProcessUsePumpError("resolution request has an unsupported exact type")
        placement = self._placement
        if placement is None:
            raise ProductProcessUsePumpError("resolution arrived before a launch placement")
        if self._resolution_seen:
            raise ProductProcessUsePumpError(
                "child submitted a duplicate or conflicting resolution"
            )
        if request.request_id != placement.request_id or request.result_id != placement.result_id:
            raise ProductProcessUsePumpError("resolution identity does not match its placement")
        if type(session_join) is not ExternalAppServerJoinReceipt or not (
            external_session_join_receipt_matches(placement.streams, session_join)
        ):
            raise ProductProcessUsePumpError("exact placement session-join receipt is required")
        self._resolution_seen = True
        reply: asyncio.Future[ProcessUseTerminalReply] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ResolutionMessage(request, session_join, reply))
        return await reply

    def _require_child_task(self) -> None:
        if self._child_task is None or asyncio.current_task() is not self._child_task:
            raise ProductProcessUsePumpError("only the tracked child task may submit requests")


class ProductProcessUseRequestPump:
    """Service one child inline in its owning task; routing callbacks add no authority."""

    def __init__(
        self,
        *,
        request_kind: ProcessUseKind,
        launch_handler: LaunchHandler,
        resolution_handler: ResolutionHandler,
        max_pending_requests: int = 1,
        retain_unresolved: bool = False,
    ) -> None:
        if request_kind not in ("TASK", "QUOTA") or type(request_kind) is not str:
            raise ValueError("request_kind must be TASK or QUOTA")
        if not callable(launch_handler) or not callable(resolution_handler):
            raise TypeError("process-use request handlers must be callable")
        if type(retain_unresolved) is not bool:
            raise ValueError("retain_unresolved must be a bool")
        if (
            type(max_pending_requests) is not int
            or not 1 <= max_pending_requests <= _MAX_PENDING_REQUESTS
        ):
            raise ValueError("max_pending_requests is outside the supported bound")
        self._request_kind: ProcessUseKind = request_kind
        self._launch_handler: LaunchHandler = launch_handler
        self._resolution_handler: ResolutionHandler = resolution_handler
        self._retain_unresolved: bool = retain_unresolved
        self._queue: asyncio.Queue[_Message] = asyncio.Queue(maxsize=max_pending_requests)
        try:
            self._owner_task: asyncio.Task[Any] | None = asyncio.current_task()
        except RuntimeError:
            self._owner_task = None
        self._child_task: asyncio.Task[Any] | None = None
        self._started: bool = False
        self._running: bool = False
        self._launch_seen: bool = False
        self._resolution_seen: bool = False
        self._placement: ProcessUseLaunchPlacement | None = None
        self._terminal_reply: ProcessUseTerminalReply | None = None
        self._unresolved: bool = False
        self._cancel_after_child: bool = False
        self._cancelled_launch_lock_source: ProfileLock | None = None
        self._active_message: _Message | None = None
        self._active_service_started: bool = False

    @property
    def unresolved(self) -> bool:
        """Whether the child or callbacks left a placement without proven resolution."""
        return self._unresolved

    @property
    def pending_request_limit(self) -> int:
        """The fixed bound of the internal request queue."""
        return self._queue.maxsize

    async def run(self, child: Coroutine[Any, Any, _T]) -> _T:
        """Run the child and service its requests in this caller task until it joins."""
        if not asyncio.iscoroutine(child):
            raise TypeError("process-use pump requires a child coroutine")
        if self._started:
            child.close()
            raise ProductProcessUsePumpError("process-use pump is one-shot")
        owner = asyncio.current_task()
        if owner is None:
            child.close()
            raise ProductProcessUsePumpError("process-use pump requires an asyncio owner task")
        if self._owner_task is not None and owner is not self._owner_task:
            child.close()
            raise ProductProcessUsePumpError("process-use pump must run in its owning task")
        if self._owner_task is None:
            self._owner_task = owner
        self._started = True
        self._running = True
        self._child_task = asyncio.create_task(
            child,
            name="product-process-use-child",
            context=contextvars.Context(),
        )
        helper: asyncio.Task[_Message] | None = None
        try:
            while True:
                helper = asyncio.create_task(
                    self._queue.get(), name="product-process-use-request-wait"
                )
                done, _pending = await asyncio.wait(
                    {self._child_task, helper}, return_when=asyncio.FIRST_COMPLETED
                )
                if helper in done:
                    message = helper.result()
                    helper = None
                    if self._child_task in done and isinstance(message, _LaunchMessage):
                        self._fail_message(
                            message,
                            ProductProcessUsePumpError(
                                "child ended before its queued launch request was serviced"
                            ),
                        )
                        return cast(_T, self._child_result())
                    self._active_message = message
                    await self._service(message)
                    self._active_message = None
                    if self._child_task.done():
                        if (
                            self._retain_unresolved
                            and self._placement is not None
                            and (self._terminal_reply is None)
                        ):
                            self._unresolved = True
                            raise ProductProcessUsePumpUnresolved(
                                "child ended before owner cleanup resolved"
                            )
                        return cast(_T, self._child_result())
                    continue
                if self._child_task in done:
                    if not self._queue.empty():
                        assert helper is not None
                        message = await helper
                        helper = None
                        if isinstance(message, _LaunchMessage):
                            self._fail_message(
                                message,
                                ProductProcessUsePumpError(
                                    "child ended before its queued launch request was serviced"
                                ),
                            )
                        else:
                            self._active_message = message
                            await self._service(message)
                            self._active_message = None
                        if (
                            self._retain_unresolved
                            and self._placement is not None
                            and (self._terminal_reply is None)
                        ):
                            self._unresolved = True
                            raise ProductProcessUsePumpUnresolved(
                                "child ended before owner cleanup resolved"
                            )
                        return cast(_T, self._child_result())
                    cancellation_seen = await self._cancel_and_join((helper,))
                    helper = None
                    if cancellation_seen:
                        raise asyncio.CancelledError
                    if (
                        self._retain_unresolved
                        and self._placement is not None
                        and (self._terminal_reply is None)
                    ):
                        self._unresolved = True
                        raise ProductProcessUsePumpUnresolved(
                            "child ended before owner cleanup resolved"
                        )
                    return cast(_T, self._child_result())
        except BaseException as error:
            if self._cancel_after_child and isinstance(error, asyncio.CancelledError):
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
                if helper is not None and not helper.done():
                    helper.cancel()
                    while not helper.done():
                        try:
                            await helper
                        except asyncio.CancelledError:
                            current = asyncio.current_task()
                            if current is not None:
                                current.uncancel()
                    if helper.cancelled():
                        helper = None
                tracked_child = self._child_task
                assert tracked_child is not None
                while not tracked_child.done():
                    try:
                        await asyncio.shield(tracked_child)
                    except asyncio.CancelledError:
                        if tracked_child.cancelled():
                            break
                        current = asyncio.current_task()
                        if current is not None:
                            current.uncancel()
                    except Exception:
                        break
                return cast(_T, self._child_result())
            cancellation_seen = False
            if helper is not None:
                if not helper.done():
                    cancellation_seen = await self._cancel_and_join((helper,))
                if helper.done() and not helper.cancelled():
                    queued = helper.result()
                    helper = None
                    cancellation_seen = (
                        await self._handle_interrupted_message(queued) or cancellation_seen
                    )
                else:
                    helper = None
            active_message = self._active_message
            if active_message is not None:
                if isinstance(active_message, _ResolutionMessage) and not (
                    self._active_service_started
                ):
                    cancellation_seen = (
                        await self._handle_interrupted_message(active_message) or cancellation_seen
                    )
                else:
                    self._unresolved = True
                    self._fail_message(
                        active_message,
                        ProductProcessUsePumpUnresolved("owner request handling was interrupted"),
                    )
                self._active_message = None
                self._active_service_started = False
            if self._retain_unresolved and (
                self._unresolved or (self._placement is not None and self._terminal_reply is None)
            ):
                if isinstance(error, asyncio.CancelledError):
                    cancellation_seen = True
                    current = asyncio.current_task()
                    if current is not None:
                        current.uncancel()
                cancellation_seen = await self._retain_owner_until_resolution() or cancellation_seen
                if cancellation_seen:
                    raise asyncio.CancelledError
                return cast(_T, self._child_result())
            cancellation_seen = await self._cancel_child_and_drain() or cancellation_seen
            if cancellation_seen and not isinstance(error, asyncio.CancelledError):
                raise asyncio.CancelledError from error
            raise error
        finally:
            self._unresolved = self._unresolved or (
                self._placement is not None and self._terminal_reply is None
            )
            tasks = tuple(task for task in (helper, self._child_task) if task is not None)
            cancellation_seen = await self._cancel_and_join(tasks)
            self._drain_queued_messages()
            self._running = False
            if cancellation_seen:
                raise asyncio.CancelledError

    async def run_with_port(
        self,
        child: Callable[[Any], Coroutine[Any, Any, _T]],
    ) -> _T:
        """Run a child with a data-only request endpoint in an empty context."""
        if not callable(child):
            raise TypeError("process-use child factory must be callable")
        channel = _ChildRequestChannel(self._queue, self._request_kind)

        async def invoke() -> _T:
            channel._bind_child(asyncio.current_task())
            try:
                return await child(channel)
            finally:
                channel._bind_child(None)

        return await self.run(invoke())

    async def _retain_owner_until_resolution(self) -> bool:
        """Keep this owner task and child pending when external cleanup is unresolved."""
        child = self._child_task
        if child is None:
            return False
        cancellation_seen = False
        drained = 0
        if not child.done():
            child.cancel()
        while self._terminal_reply is None:
            try:
                message = await self._queue.get()
            except asyncio.CancelledError:
                cancellation_seen = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
                continue
            drained += 1
            if drained > self._queue.maxsize:
                self._unresolved = True
                self._fail_message(
                    message,
                    ProductProcessUsePumpUnresolved(
                        "retained owner exceeded its bounded request queue"
                    ),
                )
                continue
            if isinstance(message, _LaunchMessage):
                self._unresolved = True
                self._fail_message(
                    message,
                    ProductProcessUsePumpUnresolved(
                        "a retained unresolved operation cannot accept another launch"
                    ),
                )
                continue
            self._active_message = message
            self._active_service_started = False
            try:
                await self._service(message)
            except asyncio.CancelledError:
                cancellation_seen = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
                self._unresolved = True
                self._fail_message(
                    message,
                    ProductProcessUsePumpUnresolved("owner resolution callback was interrupted"),
                )
            except BaseException as error:
                self._unresolved = True
                self._fail_message(
                    message,
                    ProductProcessUsePumpUnresolved(
                        "owner resolution callback did not prove cleanup"
                    ),
                )
                if isinstance(error, KeyboardInterrupt | SystemExit):
                    raise
            finally:
                self._active_message = None
                self._active_service_started = False
        while not child.done():
            try:
                await asyncio.shield(child)
            except asyncio.CancelledError:
                cancellation_seen = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
        if child.cancelled():
            if not cancellation_seen:
                raise ProductProcessUsePumpUnresolved("child canceled after owner cleanup resolved")
        else:
            child.result()
        return cancellation_seen

    async def request_launch(
        self,
        request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
        *,
        lock_source: ProfileLock,
    ) -> ProcessUseLaunchPlacement:
        """Submit one typed launch request from the tracked child task."""
        self._require_child_task()
        if type(request) not in (TaskProcessUseLaunchRequest, QuotaProcessUseLaunchRequest):
            raise ProductProcessUsePumpError("launch request has an unsupported exact type")
        expected_type = (
            TaskProcessUseLaunchRequest
            if self._request_kind == "TASK"
            else QuotaProcessUseLaunchRequest
        )
        if type(request) is not expected_type:
            raise ProductProcessUsePumpError("launch request kind does not match this child")
        if self._launch_seen or self._placement is not None:
            raise ProductProcessUsePumpError("child submitted a duplicate or conflicting launch")
        self._launch_seen = True
        reply: asyncio.Future[ProcessUseLaunchPlacement] = (
            asyncio.get_running_loop().create_future()
        )
        await self._queue.put(_LaunchMessage(request, lock_source, reply))
        return await reply

    async def request_resolution(
        self,
        request: ProcessUseResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt,
    ) -> ProcessUseTerminalReply:
        """Submit one resolution request after exact placement and session join."""
        self._require_child_task()
        if type(request) is not ProcessUseResolutionRequest:
            raise ProductProcessUsePumpError("resolution request has an unsupported exact type")
        placement = self._placement
        if placement is None:
            raise ProductProcessUsePumpError("resolution arrived before a launch placement")
        if self._resolution_seen:
            raise ProductProcessUsePumpError(
                "child submitted a duplicate or conflicting resolution"
            )
        if request.request_id != placement.request_id or request.result_id != placement.result_id:
            raise ProductProcessUsePumpError("resolution identity does not match its placement")
        if type(session_join) is not ExternalAppServerJoinReceipt or not (
            external_session_join_receipt_matches(placement.streams, session_join)
        ):
            raise ProductProcessUsePumpError("exact placement session-join receipt is required")
        self._resolution_seen = True
        reply: asyncio.Future[ProcessUseTerminalReply] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ResolutionMessage(request, session_join, reply))
        return await reply

    def _require_child_task(self) -> None:
        if not self._running or self._child_task is None:
            raise ProductProcessUsePumpError("process-use pump is not running")
        if asyncio.current_task() is not self._child_task:
            raise ProductProcessUsePumpError("only the tracked child task may submit requests")

    def _child_result(self) -> Any:
        assert self._child_task is not None
        if self._cancel_after_child:
            lock_source = self._cancelled_launch_lock_source
            assert lock_source is not None
            try:
                self._child_task.result()
            except ProductProcessUseRequestCancelled as error:
                if type(error) is not ProductProcessUseRequestCancelled:
                    raise
                if lock_source.held:
                    self._unresolved = True
                    raise ProductProcessUsePumpUnresolved(
                        "child did not release its profile lock after pre-launch refusal"
                    ) from error
            except asyncio.CancelledError:
                if lock_source.held:
                    self._unresolved = True
                    raise ProductProcessUsePumpUnresolved(
                        "cancelled child did not release its profile lock after pre-launch refusal"
                    ) from None
                raise
            else:
                if lock_source.held:
                    self._unresolved = True
                    raise ProductProcessUsePumpUnresolved(
                        "child completed without releasing its profile lock "
                        "after pre-launch refusal"
                    )
            raise asyncio.CancelledError
        try:
            result = self._child_task.result()
        except BaseException as error:
            if self._placement is not None and self._terminal_reply is None:
                self._unresolved = True
                if isinstance(error, ProductProcessUsePumpError):
                    raise
                raise ProductProcessUsePumpUnresolved(
                    "child ended before process-use resolution"
                ) from error
            raise
        if self._placement is not None and self._terminal_reply is None:
            self._unresolved = True
            raise ProductProcessUsePumpUnresolved("child ended before process-use resolution")
        return result

    async def _service(self, message: _Message) -> None:
        if self._active_message is message:
            self._active_service_started = True
        if isinstance(message, _LaunchMessage):
            if message.reply.cancelled():
                raise ProductProcessUsePumpError("child abandoned a pending launch request")
            if self._placement is not None:
                raise ProductProcessUsePumpError("child submitted a duplicate launch")
            try:
                placement = await self._launch_handler(message.request, message.lock_source)
            except ProductProcessUseRequestRejected as error:
                self._fail_message(message, error)
                self._active_message = None
                self._active_service_started = False
                return
            except ProductProcessUseRequestCancelled as error:
                # This exact callback result proves cancellation happened before external
                # launch handling. Preserve that fact for the child instead of reducing it to
                # an indistinguishable canceled Future.
                self._cancel_after_child = True
                self._cancelled_launch_lock_source = message.lock_source
                if not message.reply.done():
                    message.reply.set_exception(error)
                self._active_message = None
                self._active_service_started = False
                return
            except Exception as error:
                self._unresolved = True
                pump_error = ProductProcessUsePumpUnresolved("launch request routing failed")
                self._fail_message(message, pump_error)
                raise pump_error from error
            if type(placement) is not ProcessUseLaunchPlacement or (
                placement.request_id != message.request.request_id
            ):
                self._unresolved = True
                pump_error = ProductProcessUsePumpUnresolved(
                    "launch placement does not match its request"
                )
                self._fail_message(message, pump_error)
                raise pump_error
            self._placement = placement
            if not message.reply.done():
                message.reply.set_result(placement)
            return

        resolved_placement = self._placement
        if resolved_placement is None:
            raise ProductProcessUsePumpError("resolution arrived before a launch placement")
        if (
            message.request.request_id != resolved_placement.request_id
            or message.request.result_id != resolved_placement.result_id
        ):
            self._unresolved = True
            raise ProductProcessUsePumpUnresolved("resolution does not match its placement")
        if not external_session_join_receipt_matches(
            resolved_placement.streams, message.session_join
        ):
            self._unresolved = True
            raise ProductProcessUsePumpUnresolved(
                "resolution receipt does not match its placement streams"
            )
        try:
            terminal = await self._resolution_handler(message.request, message.session_join)
        except Exception as error:
            self._unresolved = True
            pump_error = ProductProcessUsePumpUnresolved("resolution request routing failed")
            self._fail_message(message, pump_error)
            raise pump_error from error
        if terminal is None:
            self._unresolved = True
            return
        if type(terminal) is not ProcessUseTerminalReply or (
            terminal.request_id != resolved_placement.request_id
            or terminal.result_id != resolved_placement.result_id
        ):
            self._unresolved = True
            pump_error = ProductProcessUsePumpUnresolved(
                "terminal reply does not match its placement"
            )
            self._fail_message(message, pump_error)
            raise pump_error
        self._terminal_reply = terminal
        self._unresolved = False
        if not message.reply.done():
            message.reply.set_result(terminal)

    def _fail_message(self, message: _Message, error: Exception) -> None:
        if not message.reply.done():
            child = self._child_task
            if child is not None and child.done():
                message.reply.cancel()
            else:
                message.reply.set_exception(error)

    async def _handle_interrupted_message(self, message: _Message) -> bool:
        if isinstance(message, _ResolutionMessage):
            try:
                await self._service(message)
            except BaseException as error:
                self._unresolved = True
                self._fail_message(
                    message,
                    ProductProcessUsePumpUnresolved("queued resolution was interrupted"),
                )
                if isinstance(error, asyncio.CancelledError):
                    current = asyncio.current_task()
                    if current is not None:
                        current.uncancel()
                    return True
            return False
        self._unresolved = True
        self._fail_message(
            message,
            ProductProcessUsePumpUnresolved("queued launch was refused during owner cancellation"),
        )
        return False

    async def _cancel_child_and_drain(self) -> bool:
        child = self._child_task
        if child is None:
            return False
        if not child.done():
            child.cancel()
        helper: asyncio.Task[_Message] | None = None
        drained = 0
        cancellation_seen = False
        try:
            while (
                not child.done()
                or not self._queue.empty()
                or (helper is not None and helper.done() and not helper.cancelled())
            ):
                if helper is None:
                    helper = asyncio.create_task(
                        self._queue.get(), name="product-process-use-cancel-drain"
                    )
                try:
                    done, _pending = await asyncio.wait(
                        {child, helper}, return_when=asyncio.FIRST_COMPLETED
                    )
                except asyncio.CancelledError:
                    cancellation_seen = True
                    current = asyncio.current_task()
                    if current is not None:
                        current.uncancel()
                    continue
                if helper not in done:
                    cancellation_seen = await self._cancel_and_join((helper,)) or cancellation_seen
                    helper = None
                    continue
                message = helper.result()
                helper = None
                drained += 1
                if drained > self._queue.maxsize:
                    self._fail_message(
                        message,
                        ProductProcessUsePumpUnresolved(
                            "cancellation drain exceeded its request bound"
                        ),
                    )
                    self._unresolved = True
                    continue
                if isinstance(message, _ResolutionMessage):
                    self._active_message = message
                    self._active_service_started = False
                    try:
                        while True:
                            try:
                                await self._service(message)
                            except asyncio.CancelledError:
                                cancellation_seen = True
                                current = asyncio.current_task()
                                if current is not None:
                                    current.uncancel()
                                if not self._active_service_started:
                                    continue
                                self._unresolved = True
                                self._fail_message(
                                    message,
                                    ProductProcessUsePumpUnresolved(
                                        "resolution drain was interrupted"
                                    ),
                                )
                                break
                            break
                    except BaseException as error:
                        self._unresolved = True
                        self._fail_message(
                            message,
                            ProductProcessUsePumpUnresolved("resolution drain was interrupted"),
                        )
                        if isinstance(error, asyncio.CancelledError):
                            current = asyncio.current_task()
                            if current is not None:
                                current.uncancel()
                            cancellation_seen = True
                    finally:
                        if self._terminal_reply is None and not child.done():
                            child.cancel()
                        self._active_message = None
                        self._active_service_started = False
                else:
                    self._unresolved = True
                    self._fail_message(
                        message,
                        ProductProcessUsePumpUnresolved(
                            "launch requests are refused during cancellation drain"
                        ),
                    )
        finally:
            if helper is not None:
                cancellation_seen = await self._cancel_and_join((helper,)) or cancellation_seen
            cancellation_seen = await self._cancel_and_join((child,)) or cancellation_seen
            self._drain_queued_messages()
        return cancellation_seen

    async def _cancel_and_join(self, tasks: tuple[asyncio.Task[Any], ...]) -> bool:
        pending = tuple(task for task in tasks if not task.done())
        for task in tasks:
            if task.done() and not task.cancelled():
                task.exception()
        for task in pending:
            task.cancel()
        if not pending:
            return False
        joined = asyncio.gather(*pending, return_exceptions=True)
        cancellation_seen = False
        while not joined.done():
            try:
                await asyncio.shield(joined)
            except asyncio.CancelledError:
                cancellation_seen = True
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
        return cancellation_seen

    def _drain_queued_messages(self) -> None:
        while True:
            try:
                message = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            self._fail_message(
                message, ProductProcessUsePumpError("process-use pump closed before replying")
            )


__all__ = [
    "ProductProcessUsePumpError",
    "ProductProcessUsePumpUnresolved",
    "ProductProcessUseRequestPump",
]
