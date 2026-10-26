from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fixture_task_specs import ForbiddenAdapter, LedgerAdapter, make_spec, new_state

import agent_harness.core.fixture_task as fixture_task_module
from agent_harness.core.fixture_task import FixtureTaskObservation, run_fixture_task


def _block_real_callback(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> tuple[threading.Event, threading.Event, threading.Event]:
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    original: Callable[..., Any] = getattr(fixture_task_module, name)

    def blocked(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        if not release.wait(timeout=20):
            raise TimeoutError(f"{name} release was not signaled")
        try:
            return original(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(fixture_task_module, name, blocked)
    return entered, release, finished


@pytest.mark.parametrize("callback", ["_create_task", "_close"])
async def test_outer_cancellation_drains_real_write_before_releasing_runner_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    callback: str,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    entered, release, finished = _block_real_callback(monkeypatch, callback)
    caller_event = asyncio.Event()
    adapter = LedgerAdapter()
    run = asyncio.create_task(
        run_fixture_task(
            spec,
            state,
            adapter,
            cancellation=caller_event,
            fixture_test_only=True,
        )
    )
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        run.cancel()
        await asyncio.sleep(0)
        assert not run.done()
        rival = await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
        assert rival.status == "BUSY"
        assert not finished.is_set()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert finished.is_set()
    assert not caller_event.is_set()
    assert adapter.calls == (0 if callback == "_create_task" else 1)
    followup = await run_fixture_task(spec, state, adapter, fixture_test_only=True)
    assert followup.status == "CLOSED"
    assert adapter.calls == 1


async def test_repeated_cancellation_does_not_interrupt_owned_write_drain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    entered, release, finished = _block_real_callback(monkeypatch, "_create_task")
    run = asyncio.create_task(run_fixture_task(spec, state, None, fixture_test_only=True))
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        run.cancel()
        await asyncio.sleep(0)
        run.cancel()
        await asyncio.sleep(0)
        assert not run.done()
        assert (
            await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
        ).status == "BUSY"
        assert not finished.is_set()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert finished.is_set()


@pytest.mark.parametrize("callback", ["_preflight_conflicts", "_observe"])
async def test_cancellation_keeps_runner_lock_across_preflight_and_final_observation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    callback: str,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    entered, release, finished = _block_real_callback(monkeypatch, callback)
    run = asyncio.create_task(
        run_fixture_task(spec, state, LedgerAdapter(), fixture_test_only=True)
    )
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        run.cancel()
        await asyncio.sleep(0)
        assert not run.done()
        assert (
            await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
        ).status == "BUSY"
        assert not finished.is_set()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert finished.is_set()


async def test_caller_cancellation_event_is_relayed_without_mutating_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    entered, release, finished = _block_real_callback(monkeypatch, "_create_task")
    caller_event = asyncio.Event()
    adapter = LedgerAdapter()
    run = asyncio.create_task(
        run_fixture_task(
            spec,
            state,
            adapter,
            cancellation=caller_event,
            fixture_test_only=True,
        )
    )
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        caller_event.set()
        await asyncio.sleep(0)
        assert not run.done()
        assert caller_event.is_set()
        assert (
            await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
        ).status == "BUSY"
    finally:
        release.set()

    observation = await run
    assert observation.status == "CANCELLED_BEFORE_DISPATCH"
    assert adapter.calls == 0
    assert caller_event.is_set()
    assert finished.is_set()


async def test_pre_set_caller_event_prevents_provider_dispatch(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    caller_event = asyncio.Event()
    caller_event.set()
    adapter = LedgerAdapter()

    observation = await run_fixture_task(
        spec,
        state,
        adapter,
        cancellation=caller_event,
        fixture_test_only=True,
    )

    assert observation.status == "CANCELLED_BEFORE_DISPATCH"
    assert adapter.calls == 0
    assert caller_event.is_set()


async def test_caller_event_set_before_owned_worker_starts_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    caller_event = asyncio.Event()
    observed: list[bool] = []

    async def return_busy(*args: Any, **_kwargs: Any) -> FixtureTaskObservation:
        observed.append(args[-1].is_set())
        return FixtureTaskObservation(spec_digest=spec.digest, status="BUSY")

    monkeypatch.setattr(fixture_task_module, "_run_locked", return_busy)
    asyncio.get_running_loop().call_soon(caller_event.set)

    observation = await run_fixture_task(
        spec,
        state,
        None,
        cancellation=caller_event,
        fixture_test_only=True,
    )

    assert observation.status == "BUSY"
    assert caller_event.is_set()
    assert observed == [True]


async def test_cancellation_during_relay_cleanup_still_propagates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    relay_started = asyncio.Event()
    cleanup_entered = asyncio.Event()
    cleanup_release = asyncio.Event()

    async def return_busy(*_args: Any, **_kwargs: Any) -> FixtureTaskObservation:
        await relay_started.wait()
        return FixtureTaskObservation(spec_digest=spec.digest, status="BUSY")

    async def delayed_relay(source: asyncio.Event, _target: asyncio.Event) -> None:
        relay_started.set()
        try:
            await source.wait()
        finally:
            cleanup_entered.set()
            await cleanup_release.wait()

    monkeypatch.setattr(fixture_task_module, "_run_locked", return_busy)
    monkeypatch.setattr(fixture_task_module, "_relay_cancellation", delayed_relay)
    caller_event = asyncio.Event()
    run = asyncio.create_task(
        run_fixture_task(
            spec,
            state,
            None,
            cancellation=caller_event,
            fixture_test_only=True,
        )
    )
    try:
        await asyncio.wait_for(cleanup_entered.wait(), timeout=10)
        run.cancel()
        cleanup_release.set()
    finally:
        cleanup_release.set()

    with pytest.raises(asyncio.CancelledError):
        await run


async def test_adapter_stage_cancellation_drains_before_lock_release(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingAdapter(LedgerAdapter):
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            entered.set()
            await release.wait()
            return await self.inner.execute(*args, **kwargs)

    adapter = BlockingAdapter()
    run = asyncio.create_task(run_fixture_task(spec, state, adapter, fixture_test_only=True))
    try:
        await asyncio.wait_for(entered.wait(), timeout=10)
        run.cancel()
        await asyncio.sleep(0)
        assert not run.done()
        assert (
            await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
        ).status == "BUSY"
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert adapter.calls == 1
    followup = await run_fixture_task(spec, state, ForbiddenAdapter(), fixture_test_only=True)
    assert followup.status in {"CLOSED", "WAITING_RECONCILIATION"}
    assert adapter.calls == 1
