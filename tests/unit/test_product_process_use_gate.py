from __future__ import annotations

import asyncio

import pytest

from agent_harness.runtime.product_process_use_gate import (
    ProductProcessUseGate,
    ProductProcessUseGateError,
)

GENERATION = "generation-1"


@pytest.mark.asyncio
async def test_task_and_quota_process_uses_share_one_exclusive_gate() -> None:
    gate = ProductProcessUseGate(GENERATION)
    task_entered = asyncio.Event()
    quota_waiting = asyncio.Event()
    finish_task = asyncio.Event()
    task_exited = asyncio.Event()
    quota_entered = asyncio.Event()

    async def task_use() -> None:
        async with gate.use(GENERATION):
            task_entered.set()
            await finish_task.wait()
        task_exited.set()

    async def quota_use() -> None:
        quota_waiting.set()
        async with gate.use(GENERATION):
            assert task_exited.is_set()
            quota_entered.set()

    task = asyncio.create_task(task_use())
    quota = asyncio.create_task(quota_use())
    await task_entered.wait()
    await quota_waiting.wait()
    assert not quota_entered.is_set()
    finish_task.set()
    await task
    await quota
    assert quota_entered.is_set()


@pytest.mark.asyncio
async def test_close_waits_for_admission_section_but_not_lifetime_lease() -> None:
    gate = ProductProcessUseGate(GENERATION)
    close_started = asyncio.Event()

    async with gate.use(GENERATION) as lease:

        async def close() -> None:
            close_started.set()
            await gate.close_admission(GENERATION)

        async with lease.admission(GENERATION):
            closing = asyncio.create_task(close())
            await close_started.wait()
            assert not closing.done()
        await closing
        assert gate.admission_closed
        # The lease remains held after closure, proving close did not await its lifetime.
        assert gate._lifetime_lock.locked()


@pytest.mark.asyncio
async def test_admission_and_close_linearize_and_closed_gate_cannot_reopen() -> None:
    gate = ProductProcessUseGate(GENERATION)
    close_started = asyncio.Event()

    async with gate.use(GENERATION) as lease:

        async def close() -> None:
            close_started.set()
            await gate.close_admission(GENERATION)

        async with lease.admission(GENERATION):
            closing = asyncio.create_task(close())
            await close_started.wait()
        await closing
        with pytest.raises(ProductProcessUseGateError, match="closed"):
            async with lease.admission(GENERATION):
                pytest.fail("closed admission yielded")

    await gate.close_admission(GENERATION)
    assert gate.admission_closed
    assert await gate.acquire_if_open(GENERATION) is None
    with pytest.raises(ProductProcessUseGateError, match="closed"):
        await gate.acquire(GENERATION)


@pytest.mark.asyncio
async def test_queued_lease_refuses_after_admission_closure() -> None:
    gate = ProductProcessUseGate(GENERATION)
    queued = asyncio.Event()

    async with gate.use(GENERATION):

        async def wait_for_lease() -> None:
            queued.set()
            async with gate.use(GENERATION):
                pytest.fail("queued lease acquired after close")

        waiting = asyncio.create_task(wait_for_lease())
        await queued.wait()
        await gate.close_admission(GENERATION)

    with pytest.raises(ProductProcessUseGateError, match="closed"):
        await waiting


@pytest.mark.asyncio
async def test_preclose_lease_can_drain_but_cannot_start_another_use() -> None:
    gate = ProductProcessUseGate(GENERATION)
    async with gate.use(GENERATION) as lease:
        await gate.close_admission(GENERATION)
        with pytest.raises(ProductProcessUseGateError, match="closed"):
            async with lease.admission(GENERATION):
                pytest.fail("closed admission yielded")
        # The admitted lifetime itself remains valid for drain/cleanup.
        assert lease.generation == GENERATION


@pytest.mark.asyncio
async def test_wrong_generation_and_duplicate_or_foreign_release_are_rejected() -> None:
    gate = ProductProcessUseGate(GENERATION)
    other = ProductProcessUseGate("generation-2")
    with pytest.raises(ProductProcessUseGateError, match="generation"):
        await gate.acquire("generation-2")
    with pytest.raises(ProductProcessUseGateError, match="generation"):
        await gate.close_admission("generation-2")

    async with gate.use(GENERATION) as lease:
        with pytest.raises(ProductProcessUseGateError, match="generation"):
            async with lease.admission("generation-2"):
                pytest.fail("wrong-generation admission yielded")
        with pytest.raises(ProductProcessUseGateError, match="not active"):
            other.release(lease)

    with pytest.raises(ProductProcessUseGateError, match="not active"):
        gate.release(lease)


@pytest.mark.asyncio
async def test_cancellation_and_exception_release_lifetime_and_admission_locks() -> None:
    gate = ProductProcessUseGate(GENERATION)
    entered = asyncio.Event()

    async def cancelled_use() -> None:
        async with gate.use(GENERATION) as lease:
            async with lease.admission(GENERATION):
                entered.set()
                await asyncio.Event().wait()

    cancelled = asyncio.create_task(cancelled_use())
    await entered.wait()
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled

    with pytest.raises(RuntimeError, match="expected"):
        async with gate.use(GENERATION) as lease:
            async with lease.admission(GENERATION):
                raise RuntimeError("expected")

    async with gate.use(GENERATION) as lease:
        async with lease.admission(GENERATION):
            pass


@pytest.mark.asyncio
async def test_lease_is_task_affine_and_parent_cancellation_releases_both_locks() -> None:
    gate = ProductProcessUseGate(GENERATION)
    parent_entered = asyncio.Event()
    cancel_parent = asyncio.Event()

    async def parent_use() -> None:
        async with gate.use(GENERATION) as lease:

            async def child_use() -> None:
                with pytest.raises(ProductProcessUseGateError, match="another task"):
                    async with lease.admission(GENERATION):
                        pytest.fail("child task entered parent admission")
                with pytest.raises(ProductProcessUseGateError, match="another task"):
                    gate.release(lease)

            await asyncio.create_task(child_use())
            parent_entered.set()
            await cancel_parent.wait()

    parent = asyncio.create_task(parent_use())
    await parent_entered.wait()
    parent.cancel()
    with pytest.raises(asyncio.CancelledError):
        await parent

    async with gate.use(GENERATION) as lease:
        async with lease.admission(GENERATION):
            pass


@pytest.mark.asyncio
async def test_recursive_admission_and_close_from_admission_fail_without_deadlock() -> None:
    gate = ProductProcessUseGate(GENERATION)
    async with gate.use(GENERATION) as lease:
        async with lease.admission(GENERATION):
            with pytest.raises(ProductProcessUseGateError, match="recursive"):
                async with lease.admission(GENERATION):
                    pytest.fail("recursive admission yielded")
            with pytest.raises(ProductProcessUseGateError, match="inside"):
                await gate.close_admission(GENERATION)

    await gate.close_admission(GENERATION)
    assert gate.admission_closed
