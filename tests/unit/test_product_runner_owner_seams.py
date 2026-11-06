"""ProductRunner recovery-only and generation-fenced dispatch seam tests."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from product_runner_support import make_env, reading, submit

from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.providers.base import (
    DispatchAmbiguous,
    DispatchHandoffResult,
    DispatchSubmit,
)
from agent_harness.providers.fake import FakeProviderAdapter


class BlockingQuotaAdapter:
    def __init__(self, context: Any, started: asyncio.Event, release: asyncio.Event) -> None:
        self._fake = FakeProviderAdapter(fixture_test_only=True, scenario="VERIFIED_QUOTA")
        self.capabilities = self._fake.capabilities
        self._context = context
        self._started = started
        self._release = release

    async def execute(
        self,
        request: Any,
        snapshot: Any,
        attempt: Any,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: Any = None,
        actions: tuple[Any, ...] = (),
        dispatch_handoff: DispatchSubmit | None = None,
    ) -> Any:
        assert dispatch_handoff is not None

        async def send() -> DispatchHandoffResult:
            self._started.set()
            await self._release.wait()
            return DispatchHandoffResult(status="ACKNOWLEDGED", value=None)

        receipt = await dispatch_handoff(send)
        if receipt.status == "AMBIGUOUS":
            raise DispatchAmbiguous(receipt.detail)
        if receipt.status == "NOT_STARTED":
            raise RuntimeError(receipt.detail)
        return await self._fake.execute(
            request,
            snapshot,
            attempt,
            cancellation=cancellation,
            authorizer=authorizer,
            actions=actions,
        )


async def test_stop_during_first_handoff_prevents_second_attempt(tmp_path: Path) -> None:
    env = make_env(tmp_path, profiles=("alpha", "beta"))
    env.observer.default = reading("AVAILABLE")
    await submit(env)
    handoff = GenerationDispatchHandoff("generation.one", handoff_timeout_seconds=2)
    started, release = asyncio.Event(), asyncio.Event()
    env.factory_queue.append(lambda context: BlockingQuotaAdapter(context, started, release))
    cancellation = asyncio.Event()
    runner = env.new_runner(
        dispatch_handoff=handoff,
        dispatch_generation="generation.one",
    )
    active = asyncio.create_task(runner.run(env.key(), cancellation=cancellation))
    await asyncio.wait_for(started.wait(), timeout=2)
    invocation = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, "attempt.1.1"
    )
    assert invocation is not None and invocation.phase == "DISPATCHED"

    stop_committed = False

    async def commit_stop() -> None:
        nonlocal stop_committed
        stop_committed = True
        cancellation.set()

    stop = asyncio.create_task(handoff.stop("generation.one", commit_stop))
    await asyncio.sleep(0)
    assert not stop_committed
    release.set()
    await stop
    outcome = await active
    assert stop_committed
    assert outcome.status == "DISPATCH_FENCED"
    assert len(env.bundle().attempts) == 1
    assert len(env.contexts) == 1


async def test_ambiguous_handoff_parks_task_and_recovery_never_dispatches(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha", "beta"))
    env.observer.default = reading("AVAILABLE")
    await submit(env)
    handoff = GenerationDispatchHandoff(
        "generation.one", handoff_timeout_seconds=0.01, drain_timeout_seconds=0.2
    )
    started, cancelled = asyncio.Event(), asyncio.Event()

    class AmbiguousAdapter(BlockingQuotaAdapter):
        async def execute(self, request: Any, snapshot: Any, attempt: Any, **kwargs: Any) -> Any:
            dispatch_handoff = kwargs["dispatch_handoff"]

            async def send() -> None:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

            receipt = await dispatch_handoff(send)
            if receipt.status == "AMBIGUOUS":
                raise DispatchAmbiguous(receipt.detail)
            raise AssertionError(f"unexpected handoff result: {receipt.status}")

    env.factory_queue.append(lambda context: AmbiguousAdapter(context, started, asyncio.Event()))
    runner = env.new_runner(
        dispatch_handoff=handoff,
        dispatch_generation="generation.one",
    )
    outcome = await runner.run(env.key())
    assert started.is_set() and cancelled.is_set()
    assert outcome.status == "RECOVERING"
    before = len(env.contexts)

    def forbidden_factory(context: Any) -> Any:
        raise AssertionError("recovery-only must never construct an adapter")

    recovery = await env.new_runner(adapter_factory=forbidden_factory).recover(env.key())
    assert recovery.status == "RECOVERING"
    assert len(env.contexts) == before
