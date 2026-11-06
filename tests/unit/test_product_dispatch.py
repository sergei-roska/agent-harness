"""Generation-scoped provider handoff and durable STOP fence tests."""

from __future__ import annotations

import asyncio

import pytest

from agent_harness.contracts import RunScope
from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.providers.base import DispatchFenceBlocked
from agent_harness.state import ProviderInvocationKey


def invocation_key() -> ProviderInvocationKey:
    return ProviderInvocationKey(
        scope=RunScope(project_id="project.owner", task_id="task.owner", run_id="run.1"),
        attempt_id="attempt.1.1",
        request_id="request.1.1",
    )


async def test_stop_waits_for_handoff_ack_then_blocks_following_request() -> None:
    handoff = GenerationDispatchHandoff("generation.one", handoff_timeout_seconds=1)
    send_started = asyncio.Event()
    release_send = asyncio.Event()
    marker_calls = 0
    send_calls = 0
    stop_committed = False

    async def marker() -> None:
        nonlocal marker_calls
        marker_calls += 1

    async def send() -> str:
        nonlocal send_calls
        send_calls += 1
        send_started.set()
        await release_send.wait()
        return "ack"

    dispatch = asyncio.create_task(
        handoff.handoff("generation.one", invocation_key(), marker, send)
    )
    await asyncio.wait_for(send_started.wait(), timeout=1)

    async def commit_stop() -> None:
        nonlocal stop_committed
        stop_committed = True

    stop = asyncio.create_task(handoff.stop("generation.one", commit_stop))
    await asyncio.sleep(0)
    assert not stop_committed
    release_send.set()
    receipt = await dispatch
    await stop
    assert receipt.status == "ACKNOWLEDGED" and receipt.value == "ack"
    assert stop_committed and marker_calls == 1 and send_calls == 1

    next_receipt = await handoff.handoff("generation.one", invocation_key(), marker, send)
    assert next_receipt.status == "NOT_STARTED"
    assert marker_calls == 1 and send_calls == 1


async def test_ambiguous_handoff_cancels_and_drains_before_stop() -> None:
    handoff = GenerationDispatchHandoff(
        "generation.one", handoff_timeout_seconds=0.01, drain_timeout_seconds=0.2
    )
    cancelled = asyncio.Event()

    async def send() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    receipt = await handoff.handoff("generation.one", invocation_key(), _noop, send)
    assert receipt.status == "AMBIGUOUS"
    assert cancelled.is_set()
    committed = False

    async def commit_stop() -> None:
        nonlocal committed
        committed = True

    await handoff.stop("generation.one", commit_stop)
    assert committed


async def test_undrained_handoff_blocks_stop_and_all_later_dispatch() -> None:
    handoff = GenerationDispatchHandoff(
        "generation.one", handoff_timeout_seconds=0.01, drain_timeout_seconds=0.01
    )
    release = asyncio.Event()

    async def send() -> None:
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                continue

    receipt = await handoff.handoff("generation.one", invocation_key(), _noop, send)
    assert receipt.status == "AMBIGUOUS"
    committed = False

    async def commit_stop() -> None:
        nonlocal committed
        committed = True

    with pytest.raises(DispatchFenceBlocked):
        await handoff.stop("generation.one", commit_stop)
    assert not committed
    next_receipt = await handoff.handoff("generation.one", invocation_key(), _noop, send)
    assert next_receipt.status == "NOT_STARTED"
    release.set()
    await asyncio.sleep(0)


async def test_repeated_cancellation_cannot_release_stop_fence_during_drain() -> None:
    handoff = GenerationDispatchHandoff(
        "generation.one", handoff_timeout_seconds=0.01, drain_timeout_seconds=0.2
    )
    send_started, release_send, send_finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def send() -> None:
        send_started.set()
        try:
            while not release_send.is_set():
                try:
                    await release_send.wait()
                except asyncio.CancelledError:
                    continue
        finally:
            send_finished.set()

    dispatch = asyncio.create_task(handoff.handoff("generation.one", invocation_key(), _noop, send))
    await asyncio.wait_for(send_started.wait(), timeout=1)
    await asyncio.sleep(0.03)  # the handoff has timed out and is draining the send
    dispatch.cancel()
    dispatch.cancel()
    committed = False

    async def commit_stop() -> None:
        nonlocal committed
        committed = True

    stop = asyncio.create_task(handoff.stop("generation.one", commit_stop))
    await asyncio.sleep(0.03)
    assert not committed and not stop.done()
    with pytest.raises(DispatchFenceBlocked):
        await stop
    with pytest.raises(asyncio.CancelledError):
        await dispatch
    assert not committed
    release_send.set()
    await asyncio.wait_for(send_finished.wait(), timeout=1)


async def test_stale_generation_never_marks_or_submits() -> None:
    handoff = GenerationDispatchHandoff("generation.one", generation_is_active=_inactive_generation)
    marked = False
    sent = False

    async def marker() -> None:
        nonlocal marked
        marked = True

    async def send() -> None:
        nonlocal sent
        sent = True

    receipt = await handoff.handoff("generation.one", invocation_key(), marker, send)
    assert receipt.status == "NOT_STARTED"
    assert not marked and not sent


async def _inactive_generation(generation: str) -> bool:
    return False


async def _noop() -> None:
    return None
