"""Offline tests for the inline Product process-use request pump."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agent_harness.contracts.execution import RunScope
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    ExternalAppServerClient,
    OutgoingVerdict,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.runtime.product_process_use_pump import (
    ProductProcessUsePumpError,
    ProductProcessUsePumpUnresolved,
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestPump,
    _LaunchMessage,
    _ResolutionMessage,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state.invocations import ProviderInvocationKey


def _profile_lock_identity() -> HeldProfileLockIdentity:
    return HeldProfileLockIdentity(
        profile_id="profile.main",
        device=1,
        inode=2,
        uid=1000,
        file_type=32768,
        mode=384,
        link_count=1,
    )


def _task_request(**overrides: object) -> TaskProcessUseLaunchRequest:
    values: dict[str, object] = {
        "request_id": "request.task",
        "runtime_id": "runtime.main",
        "generation_id": "1",
        "capsule_digest": "a" * 64,
        "provider_id": "provider.codex",
        "profile_id": "profile.main",
        "settings_digest": "b" * 64,
        "argv": ("/usr/bin/codex", "app-server"),
        "environment": {"PATH": "/usr/bin"},
        "cwd": "/tmp/project",
        "profile_lock": _profile_lock_identity(),
        "invocation_key": ProviderInvocationKey(
            scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            attempt_id="attempt.one",
            request_id="provider-request.one",
        ),
        "attempt_id": "attempt.one",
        "plan_digest": "c" * 64,
    }
    values.update(overrides)
    return TaskProcessUseLaunchRequest(**values)  # type: ignore[arg-type]


def _quota_request(**overrides: object) -> QuotaProcessUseLaunchRequest:
    values: dict[str, object] = {
        "request_id": "request.quota",
        "runtime_id": "runtime.main",
        "generation_id": "1",
        "capsule_digest": "a" * 64,
        "provider_id": "provider.codex",
        "profile_id": "profile.main",
        "settings_digest": "b" * 64,
        "argv": ("/usr/bin/codex", "app-server"),
        "environment": {"PATH": "/usr/bin"},
        "cwd": "/tmp/project",
        "profile_lock": _profile_lock_identity(),
        "observation_id": "observation.one",
    }
    values.update(overrides)
    return QuotaProcessUseLaunchRequest(**values)  # type: ignore[arg-type]


def _streams() -> AppServerStreams:
    return AppServerStreams(
        AppServerStdin(cast(Any, object())),
        AppServerReader(asyncio.StreamReader()),
        AppServerReader(asyncio.StreamReader()),
    )


async def _receipt(streams: AppServerStreams) -> Any:
    session = ExternalAppServerClient(
        streams, check_outgoing=lambda _method, _params: OutgoingVerdict(True)
    )
    receipt = await session.close()
    assert receipt is not None
    return receipt


def _pump(
    *,
    kind: str = "TASK",
    placement: ProcessUseLaunchPlacement | None = None,
    terminal: ProcessUseTerminalReply | None = None,
    launch_handler: Any = None,
    resolution_handler: Any = None,
    max_pending_requests: int = 1,
) -> ProductProcessUseRequestPump:
    async def launch(request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        if launch_handler is not None:
            return cast(ProcessUseLaunchPlacement, await launch_handler(request, _lock_source))
        assert placement is not None
        return placement

    async def resolve(
        request: ProcessUseResolutionRequest, _session_join: Any
    ) -> ProcessUseTerminalReply | None:
        if resolution_handler is not None:
            return cast(
                ProcessUseTerminalReply | None, await resolution_handler(request, _session_join)
            )
        assert terminal is not None
        return terminal

    return ProductProcessUseRequestPump(
        request_kind=cast(Any, kind),
        launch_handler=launch,
        resolution_handler=resolve,
        max_pending_requests=max_pending_requests,
    )


def _assert_no_pump_tasks() -> None:
    names = {
        "product-process-use-child",
        "product-process-use-request-wait",
        "product-process-use-cancel-drain",
    }
    assert not any(task.get_name() in names and not task.done() for task in asyncio.all_tasks())


@pytest.mark.parametrize("kind", ["TASK", "QUOTA"])
async def test_routes_typed_launch_and_correlated_resolution_in_owner_task(kind: str) -> None:
    streams = _streams()
    request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest = (
        _task_request() if kind == "TASK" else _quota_request()
    )
    placement = ProcessUseLaunchPlacement(request.request_id, "result.one", streams)
    session_join = await _receipt(streams)
    resolution = ProcessUseResolutionRequest(request.request_id, "result.one", "FINISH")
    terminal = ProcessUseTerminalReply(request.request_id, "result.one", "RESOLVED")
    owner_task = asyncio.current_task()
    routed_launches: list[Any] = []
    routed_resolutions: list[Any] = []

    async def launch_handler(value: Any, lock_source: Any) -> ProcessUseLaunchPlacement:
        assert asyncio.current_task() is owner_task
        routed_launches.append((value, lock_source))
        return placement

    async def resolution_handler(
        value: ProcessUseResolutionRequest, receipt: Any
    ) -> ProcessUseTerminalReply:
        assert asyncio.current_task() is owner_task
        routed_resolutions.append((value, receipt))
        return terminal

    pump = _pump(
        kind=kind,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
    )
    lock_source = cast(ProfileLock, object())

    async def child() -> str:
        placed = await pump.request_launch(request, lock_source=lock_source)
        assert placed is placement
        reply = await pump.request_resolution(resolution, session_join=session_join)
        assert reply is terminal
        return "child joined"

    assert await pump.run(child()) == "child joined"
    assert routed_launches == [(request, lock_source)]
    assert routed_resolutions == [(resolution, session_join)]
    assert not pump.unresolved
    _assert_no_pump_tasks()


async def test_resolved_cleanup_reply_is_separate_from_provider_task_failure() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    receipt = await _receipt(streams)
    pump = _pump(placement=placement, terminal=terminal)

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        reply = await pump.request_resolution(
            ProcessUseResolutionRequest("request.task", "result.one", "FINISH"),
            session_join=receipt,
        )
        assert reply is terminal
        raise RuntimeError("provider Task failed after cleanup")

    with pytest.raises(RuntimeError, match="provider Task failed after cleanup"):
        await pump.run(child())
    assert cast(Any, pump)._terminal_reply is terminal
    assert not pump.unresolved
    _assert_no_pump_tasks()


async def test_rejects_task_quota_confusion_and_foreign_child_task() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    pump = _pump(kind="TASK", placement=placement)
    request = _quota_request(request_id="request.task")

    async def child() -> None:
        async def foreign_request() -> Any:
            return await pump.request_launch(request, lock_source=cast(ProfileLock, object()))

        foreign = asyncio.create_task(foreign_request())
        with pytest.raises(ProductProcessUsePumpError, match="tracked child task"):
            await foreign
        with pytest.raises(ProductProcessUsePumpError, match="kind does not match"):
            await pump.request_launch(request, lock_source=cast(ProfileLock, object()))

    await pump.run(child())
    _assert_no_pump_tasks()


async def test_pump_must_run_in_constructor_owner_task() -> None:
    streams = _streams()
    pump = _pump(placement=ProcessUseLaunchPlacement("request.task", "result.one", streams))

    async def child() -> str:
        return "done"

    child_coroutine = child()

    async def foreign_run() -> str:
        return await pump.run(child_coroutine)

    foreign = asyncio.create_task(foreign_run())
    with pytest.raises(ProductProcessUsePumpError, match="must run in its owning task"):
        await foreign
    child_coroutine.close()

    assert await pump.run(child()) == "done"
    _assert_no_pump_tasks()


async def test_queue_is_bounded_and_validates_configured_capacity() -> None:
    streams = _streams()
    pump = _pump(placement=ProcessUseLaunchPlacement("request.task", "result.one", streams))
    assert pump.pending_request_limit == 1
    assert pump._queue.maxsize == 1
    with pytest.raises(ValueError, match="outside the supported bound"):
        _pump(max_pending_requests=0)
    with pytest.raises(ValueError, match="outside the supported bound"):
        _pump(max_pending_requests=17)


async def test_canceled_queued_launch_future_is_rejected_before_routing() -> None:
    routed: list[Any] = []

    async def launch_handler(request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        routed.append(request)
        return ProcessUseLaunchPlacement(request.request_id, "result.one", _streams())

    pump = _pump(launch_handler=launch_handler)
    reply: asyncio.Future[ProcessUseLaunchPlacement] = asyncio.get_running_loop().create_future()
    reply.cancel()
    message = _LaunchMessage(_task_request(), cast(ProfileLock, object()), reply)

    with pytest.raises(ProductProcessUsePumpError, match="abandoned a pending launch"):
        await pump._service(message)
    assert routed == []


async def test_pre_handler_launch_cancellation_is_delivered_as_typed_refusal() -> None:
    callback_calls: list[str] = []

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        callback_calls.append("preflight")
        raise ProductProcessUseRequestCancelled("owner canceled before handler entry")

    pump = _pump(launch_handler=launch_handler)
    observed: list[BaseException] = []
    lock_state = SimpleNamespace(held=True)
    lock_source = cast(ProfileLock, lock_state)

    async def child() -> str:
        try:
            await pump.request_launch(_task_request(), lock_source=lock_source)
        except ProductProcessUseRequestCancelled as error:
            observed.append(error)
            lock_state.held = False
            return "proven-prelaunch-cancel"
        raise AssertionError("typed pre-handler cancellation was lost")

    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    assert len(callback_calls) == 1
    assert len(observed) == 1
    assert not pump.unresolved
    assert pump._placement is None
    _assert_no_pump_tasks()


async def test_parent_cancel_propagates_after_child_processes_pre_handler_refusal() -> None:
    handler_entered = asyncio.Event()
    never_continue = asyncio.Event()
    cleanup_started = asyncio.Event()
    finish_cleanup = asyncio.Event()
    child_cleanup = asyncio.Event()
    lock_state = SimpleNamespace(held=True)
    lock_source = cast(ProfileLock, lock_state)

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        handler_entered.set()
        try:
            await never_continue.wait()
        except asyncio.CancelledError as error:
            raise ProductProcessUseRequestCancelled(
                "cancelled before launch handler entry"
            ) from error
        raise AssertionError("launch handler unexpectedly continued")

    pump = _pump(launch_handler=launch_handler)

    async def child() -> str:
        try:
            await pump.request_launch(_task_request(), lock_source=lock_source)
        except ProductProcessUseRequestCancelled:
            cleanup_started.set()
            await finish_cleanup.wait()
            lock_state.held = False
            child_cleanup.set()
            return "lock-cleanup-complete"
        raise AssertionError("pre-handler cancellation proof was lost")

    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_owner() -> None:
        await handler_entered.wait()
        owner.cancel()

    async def cancel_owner_again_during_cleanup() -> None:
        await cleanup_started.wait()
        owner.cancel()
        await asyncio.sleep(0)
        finish_cleanup.set()

    canceller = asyncio.create_task(cancel_owner())
    cleanup_canceller = asyncio.create_task(cancel_owner_again_during_cleanup())
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await canceller
    await cleanup_canceller
    assert child_cleanup.is_set()
    assert pump._placement is None
    assert not pump.unresolved
    while owner.cancelling():
        owner.uncancel()
    _assert_no_pump_tasks()


async def test_parent_cancel_does_not_hide_child_cleanup_error_after_prelaunch_refusal() -> None:
    handler_entered = asyncio.Event()
    never_continue = asyncio.Event()
    lock_source = cast(ProfileLock, SimpleNamespace(held=True))

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        handler_entered.set()
        try:
            await never_continue.wait()
        except asyncio.CancelledError as error:
            raise ProductProcessUseRequestCancelled(
                "cancelled before launch handler entry"
            ) from error
        raise AssertionError("launch handler unexpectedly continued")

    pump = _pump(launch_handler=launch_handler)

    async def child() -> str:
        try:
            await pump.request_launch(_task_request(), lock_source=lock_source)
        except ProductProcessUseRequestCancelled:
            raise RuntimeError("profile lock cleanup failed")
        raise AssertionError("pre-handler cancellation proof was lost")

    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_owner() -> None:
        await handler_entered.wait()
        owner.cancel()

    canceller = asyncio.create_task(cancel_owner())
    with pytest.raises(RuntimeError, match="profile lock cleanup failed"):
        await pump.run(child())
    await canceller
    assert pump._placement is None
    assert not pump.unresolved
    while owner.cancelling():
        owner.uncancel()
    _assert_no_pump_tasks()


async def test_cancelled_child_with_held_lock_is_unresolved_after_prelaunch_refusal() -> None:
    lock_state = SimpleNamespace(held=True)
    lock_source = cast(ProfileLock, lock_state)

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        raise ProductProcessUseRequestCancelled("owner canceled before handler entry")

    pump = _pump(launch_handler=launch_handler)

    async def child() -> str:
        try:
            await pump.request_launch(_task_request(), lock_source=lock_source)
        except ProductProcessUseRequestCancelled:
            raise asyncio.CancelledError
        raise AssertionError("pre-handler cancellation proof was lost")

    with pytest.raises(ProductProcessUsePumpUnresolved, match="profile lock"):
        await pump.run(child())
    assert lock_state.held
    assert pump.unresolved
    assert pump._placement is None
    _assert_no_pump_tasks()


async def test_rejects_resolution_before_launch_and_queued_launch_after_child_exit() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    pump = _pump(placement=placement)
    resolution = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")

    async def out_of_order() -> None:
        await pump.request_resolution(resolution, session_join=await _receipt(streams))

    with pytest.raises(ProductProcessUsePumpError, match="before a launch placement"):
        await pump.run(out_of_order())

    queued_streams = _streams()
    queued_placement = ProcessUseLaunchPlacement("request.task", "result.two", queued_streams)
    launches: list[Any] = []

    async def launch_handler(request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        launches.append(request)
        return queued_placement

    queued_pump = _pump(placement=queued_placement, launch_handler=launch_handler)
    queued_request = _task_request()
    queued_reply: asyncio.Future[ProcessUseLaunchPlacement] = (
        asyncio.get_running_loop().create_future()
    )
    await queued_pump._queue.put(
        _LaunchMessage(queued_request, cast(ProfileLock, object()), queued_reply)
    )

    async def exits() -> str:
        await asyncio.sleep(0)
        return "done"

    assert await queued_pump.run(exits()) == "done"
    assert launches == []
    assert queued_reply.cancelled()
    _assert_no_pump_tasks()

    canceled_pump = _pump(placement=queued_placement, launch_handler=launch_handler)
    canceled_reply: asyncio.Future[ProcessUseLaunchPlacement] = (
        asyncio.get_running_loop().create_future()
    )
    await canceled_pump._queue.put(
        _LaunchMessage(queued_request, cast(ProfileLock, object()), canceled_reply)
    )

    async def cancels_before_service() -> None:
        current = asyncio.current_task()
        assert current is not None
        current.cancel()
        await asyncio.sleep(0)

    with pytest.raises(asyncio.CancelledError):
        await canceled_pump.run(cancels_before_service())
    assert launches == []
    assert canceled_reply.cancelled()
    _assert_no_pump_tasks()


async def test_queued_resolution_is_serviced_before_simultaneous_child_exit() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "FINISH")
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    routed: list[ProcessUseResolutionRequest] = []

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt_value: Any
    ) -> ProcessUseTerminalReply:
        routed.append(value)
        return terminal

    pump = _pump(placement=placement, terminal=terminal, resolution_handler=resolution_handler)
    internals = cast(Any, pump)
    internals._placement = placement
    internals._launch_seen = True
    internals._resolution_seen = True
    reply: asyncio.Future[ProcessUseTerminalReply] = asyncio.get_running_loop().create_future()
    await pump._queue.put(_ResolutionMessage(request, receipt, reply))

    async def exits() -> str:
        await asyncio.sleep(0)
        return "done"

    assert await pump.run(exits()) == "done"
    assert routed == [request]
    assert reply.result() is terminal
    _assert_no_pump_tasks()


async def test_rejects_wrong_placement_receipt_and_terminal_reply_identity() -> None:
    streams = _streams()
    foreign_streams = _streams()
    wrong_placement = ProcessUseLaunchPlacement("request.other", "result.one", streams)
    pump = _pump(placement=wrong_placement)

    async def wrong_placement_child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))

    with pytest.raises(ProductProcessUsePumpUnresolved, match="does not match its request"):
        await pump.run(wrong_placement_child())
    assert pump.unresolved

    correct_placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    wrong_terminal = ProcessUseTerminalReply("request.task", "result.other", "RESOLVED")
    second = _pump(placement=correct_placement, terminal=wrong_terminal)
    good_receipt = await _receipt(streams)

    async def mismatched_terminal_child() -> None:
        await second.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        await second.request_resolution(
            ProcessUseResolutionRequest("request.task", "result.one", "FINISH"),
            session_join=await _receipt(foreign_streams),
        )

    with pytest.raises(ProductProcessUsePumpError, match="exact placement session-join"):
        await second.run(mismatched_terminal_child())
    assert second.unresolved

    third = _pump(placement=correct_placement, terminal=wrong_terminal)

    async def wrong_reply_child() -> None:
        await third.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        await third.request_resolution(
            ProcessUseResolutionRequest("request.task", "result.one", "FINISH"),
            session_join=good_receipt,
        )

    with pytest.raises(ProductProcessUsePumpUnresolved, match="terminal reply does not match"):
        await third.run(wrong_reply_child())
    assert third.unresolved
    _assert_no_pump_tasks()


async def test_child_exit_after_placement_is_explicitly_unresolved() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    pump = _pump(placement=placement)

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        return None

    with pytest.raises(
        ProductProcessUsePumpUnresolved, match="ended before process-use resolution"
    ):
        await pump.run(child())
    assert pump.unresolved
    _assert_no_pump_tasks()


async def test_unresolved_cleanup_keeps_child_reply_pending_until_owner_cancellation() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")
    routed = asyncio.Event()
    child_finally = asyncio.Event()
    pump_holder: list[ProductProcessUseRequestPump] = []

    async def resolution_handler(
        _request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply | None:
        routed.set()
        return None

    async def owner_run() -> None:
        pump = _pump(placement=placement, resolution_handler=resolution_handler)
        pump_holder.append(pump)

        async def child() -> None:
            await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
            try:
                await pump.request_resolution(request, session_join=receipt)
            finally:
                child_finally.set()

        await pump.run(child())

    owner = asyncio.create_task(owner_run(), name="unresolved-cleanup-owner")
    await routed.wait()
    pump = pump_holder[0]
    child_task = cast(Any, pump)._child_task
    assert child_task is not None
    assert pump.unresolved
    assert cast(Any, pump)._terminal_reply is None
    assert not child_task.done()
    assert not owner.done()

    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    assert child_finally.is_set()
    assert child_task.cancelled()
    assert pump.unresolved
    assert cast(Any, pump)._terminal_reply is None
    _assert_no_pump_tasks()


async def test_rejects_duplicate_launch_and_conflicting_resolution() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    launch_calls: list[Any] = []
    resolution_calls: list[Any] = []

    async def launch_handler(request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        launch_calls.append(request)
        return placement

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        resolution_calls.append(request)
        return terminal

    pump = _pump(
        placement=placement,
        terminal=terminal,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
    )

    async def duplicate_launch() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))

    with pytest.raises(ProductProcessUsePumpError, match="duplicate or conflicting launch"):
        await pump.run(duplicate_launch())
    assert len(launch_calls) == 1
    assert pump.unresolved

    fresh = _pump(
        placement=placement,
        terminal=terminal,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
    )
    receipt = await _receipt(streams)

    async def conflicting_resolution() -> None:
        await fresh.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        await fresh.request_resolution(
            ProcessUseResolutionRequest("request.task", "result.other", "ABORT"),
            session_join=receipt,
        )

    with pytest.raises(ProductProcessUsePumpError, match="does not match its placement"):
        await fresh.run(conflicting_resolution())
    assert resolution_calls == []
    assert fresh.unresolved
    _assert_no_pump_tasks()


async def test_child_failure_after_placement_is_joined_and_unresolved() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    pump = _pump(placement=placement)
    joined = asyncio.Event()

    async def child() -> None:
        try:
            await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
            raise RuntimeError("adapter failed")
        finally:
            joined.set()

    with pytest.raises(
        ProductProcessUsePumpUnresolved, match="ended before process-use resolution"
    ):
        await pump.run(child())
    assert joined.is_set()
    assert pump.unresolved
    _assert_no_pump_tasks()


async def test_owner_cancellation_drains_exact_child_resolution_and_joins_helpers() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    child_cancelling = asyncio.Event()
    resolved: list[ProcessUseResolutionRequest] = []

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        return placement

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        resolved.append(request)
        return terminal

    pump = _pump(
        placement=placement,
        terminal=terminal,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
    )
    receipt = await _receipt(streams)
    child_started = asyncio.Event()
    child_cancelling = asyncio.Event()
    continue_cleanup = asyncio.Event()

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        try:
            child_started.set()
            await asyncio.Event().wait()
        finally:
            child_cancelling.set()
            await continue_cleanup.wait()
            await pump.request_resolution(
                ProcessUseResolutionRequest("request.task", "result.one", "ABORT"),
                session_join=receipt,
            )

    async def cancel_owner(owner: asyncio.Task[Any]) -> None:
        await child_started.wait()
        owner.cancel()
        await child_cancelling.wait()
        owner.cancel()
        continue_cleanup.set()

    owner = asyncio.current_task()
    assert owner is not None
    canceller = asyncio.create_task(cancel_owner(owner))
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await canceller
    assert child_cancelling.is_set()
    assert resolved == [ProcessUseResolutionRequest("request.task", "result.one", "ABORT")]
    assert not pump.unresolved
    _assert_no_pump_tasks()


async def test_owner_cancellation_joins_child_after_unresolved_abort_without_reply() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")
    child_started = asyncio.Event()
    child_cancelling = asyncio.Event()
    unresolved_routed = asyncio.Event()

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply | None:
        assert value is request
        unresolved_routed.set()
        return None

    pump = _pump(placement=placement, resolution_handler=resolution_handler)

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        try:
            child_started.set()
            await asyncio.Event().wait()
        finally:
            child_cancelling.set()
            await pump.request_resolution(request, session_join=receipt)

    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_owner() -> None:
        await child_started.wait()
        owner.cancel()

    canceller = asyncio.create_task(cancel_owner())
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await canceller
    child_task = cast(Any, pump)._child_task
    assert child_cancelling.is_set()
    assert unresolved_routed.is_set()
    assert child_task is not None and child_task.cancelled()
    assert pump.unresolved
    assert cast(Any, pump)._terminal_reply is None
    _assert_no_pump_tasks()


async def test_retained_owner_services_abort_and_keeps_same_task_until_resolution() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")
    child_started = asyncio.Event()
    cleanup_release = asyncio.Event()
    routed: list[ProcessUseResolutionRequest] = []

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        routed.append(value)
        while not cleanup_release.is_set():
            try:
                await cleanup_release.wait()
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None:
                    current.uncancel()
        return terminal

    async def launch_handler(_request: Any, _lock: Any) -> ProcessUseLaunchPlacement:
        return placement

    pump_holder: list[ProductProcessUseRequestPump] = []

    async def child() -> None:
        pump = pump_holder[0]
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        try:
            child_started.set()
            await asyncio.Event().wait()
        finally:
            await pump.request_resolution(request, session_join=receipt)

    async def owner_run() -> None:
        pump = ProductProcessUseRequestPump(
            request_kind="TASK",
            launch_handler=launch_handler,
            resolution_handler=resolution_handler,
            retain_unresolved=True,
        )
        pump_holder.append(pump)
        await pump.run(child())

    owner = asyncio.create_task(owner_run(), name="retained-process-use-owner")
    await child_started.wait()
    owner.cancel()
    await asyncio.sleep(0)
    owner.cancel()
    await asyncio.sleep(0)
    assert not owner.done()
    assert not routed
    cleanup_release.set()
    with pytest.raises(asyncio.CancelledError):
        await owner
    pump = pump_holder[0]
    assert routed == [request]
    assert pump.unresolved is False
    assert cast(Any, pump)._terminal_reply is terminal
    _assert_no_pump_tasks()


async def test_canceled_child_resolution_future_still_routes_abort_and_records_reply() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")
    queued = asyncio.Event()
    resume_service = asyncio.Event()
    routed: list[ProcessUseResolutionRequest] = []

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _session_join: Any
    ) -> ProcessUseTerminalReply:
        routed.append(value)
        return terminal

    pump = _pump(placement=placement, terminal=terminal, resolution_handler=resolution_handler)
    original_service = pump._service

    async def delayed_service(message: Any) -> None:
        if isinstance(message, _ResolutionMessage):
            queued.set()
            await resume_service.wait()
        await original_service(message)

    cast(Any, pump)._service = delayed_service

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        await pump.request_resolution(request, session_join=receipt)

    async def cancel_child() -> None:
        await queued.wait()
        child_task = pump._child_task
        assert child_task is not None
        child_task.cancel()
        resume_service.set()

    canceller = asyncio.create_task(cancel_child())
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await canceller
    assert routed == [request]
    assert cast(Any, pump)._terminal_reply is terminal
    assert not pump.unresolved
    _assert_no_pump_tasks()


async def test_captured_abort_survives_child_and_owner_cancellation_before_service() -> None:
    streams = _streams()
    placement = ProcessUseLaunchPlacement("request.task", "result.one", streams)
    terminal = ProcessUseTerminalReply("request.task", "result.one", "RESOLVED")
    receipt = await _receipt(streams)
    request = ProcessUseResolutionRequest("request.task", "result.one", "ABORT")
    child_started = asyncio.Event()
    child_cancelling = asyncio.Event()
    message_dequeued = asyncio.Event()
    resume_service = asyncio.Event()
    routed: list[ProcessUseResolutionRequest] = []

    async def resolution_handler(
        value: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        routed.append(value)
        return terminal

    pump = _pump(placement=placement, terminal=terminal, resolution_handler=resolution_handler)
    original_service = pump._service

    async def delayed_service(message: Any) -> None:
        if isinstance(message, _ResolutionMessage):
            message_dequeued.set()
            await resume_service.wait()
        await original_service(message)

    cast(Any, pump)._service = delayed_service

    async def child() -> None:
        await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        try:
            child_started.set()
            await asyncio.Event().wait()
        finally:
            child_cancelling.set()
            await asyncio.sleep(0)
            await pump.request_resolution(request, session_join=receipt)

    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_owner_once() -> None:
        await child_started.wait()
        owner.cancel()

    async def cancel_after_dequeue() -> None:
        await message_dequeued.wait()
        child_task = pump._child_task
        assert child_task is not None
        child_task.cancel()
        owner.cancel()
        resume_service.set()

    first_cancel = asyncio.create_task(cancel_owner_once())
    second_cancel = asyncio.create_task(cancel_after_dequeue())
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await first_cancel
    await second_cancel
    assert child_cancelling.is_set()
    assert routed == [request]
    assert cast(Any, pump)._terminal_reply is terminal
    assert not pump.unresolved
    _assert_no_pump_tasks()


async def test_launch_callback_failure_joins_child_and_marks_uncertain() -> None:
    child_finally = asyncio.Event()

    async def launch_handler(_request: Any, _lock_source: Any) -> Any:
        raise RuntimeError("route failed")

    pump = _pump(launch_handler=launch_handler)

    async def child() -> None:
        try:
            await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        finally:
            child_finally.set()

    with pytest.raises(ProductProcessUsePumpUnresolved, match="launch request routing failed"):
        await pump.run(child())
    assert child_finally.is_set()
    assert pump.unresolved
    _assert_no_pump_tasks()


async def test_owner_cancellation_during_launch_handler_marks_uncertainty_and_joins() -> None:
    launch_started = asyncio.Event()
    child_finally = asyncio.Event()

    async def launch_handler(_request: Any, _lock_source: Any) -> ProcessUseLaunchPlacement:
        launch_started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    pump = _pump(launch_handler=launch_handler)

    async def child() -> None:
        try:
            await pump.request_launch(_task_request(), lock_source=cast(ProfileLock, object()))
        finally:
            child_finally.set()

    owner = asyncio.current_task()
    assert owner is not None

    async def cancel_owner() -> None:
        await launch_started.wait()
        owner.cancel()

    canceller = asyncio.create_task(cancel_owner())
    with pytest.raises(asyncio.CancelledError):
        await pump.run(child())
    await canceller
    assert child_finally.is_set()
    assert pump.unresolved
    _assert_no_pump_tasks()


async def test_teardown_observes_exception_from_already_finished_task() -> None:
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, Any]] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))

    async def fail() -> None:
        raise RuntimeError("teardown failed")

    try:
        task = asyncio.create_task(fail(), name="finished-teardown-failure")
        await asyncio.sleep(0)
        assert task.done()
        await _pump()._cancel_and_join((task,))
        assert cast(Any, task)._log_traceback is False
        del task
        await asyncio.sleep(0)
        assert unhandled == []
    finally:
        loop.set_exception_handler(previous_handler)
