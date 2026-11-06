"""Generation-scoped split-phase provider request handoff shared with STOP."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from agent_harness.providers.base import (
    DispatchFenceBlocked,
    DispatchHandoffResult,
    DispatchNotStarted,
)
from agent_harness.state import ProviderInvocationKey

_Action = Callable[[], Awaitable[Any]]
_Marker = Callable[[], Awaitable[Any]]
_StopCommit = Callable[[], Awaitable[Any]]
_GenerationCheck = Callable[[str], Awaitable[bool]]


class DispatchHandoffPort(Protocol):
    """Port shared by ProductRunner request submission and the owner's STOP transition."""

    async def handoff(
        self,
        generation: str,
        invocation_key: ProviderInvocationKey,
        mark_dispatched: _Marker,
        submit: _Action,
    ) -> DispatchHandoffResult: ...

    async def stop(self, generation: str, durable_stop_commit: _StopCommit) -> None: ...


class GenerationDispatchHandoff:
    """Serialize a bounded request send/ack against a durable generation STOP transition.

    A timed-out send is cancelled and drained while the fence is held. If it cannot be drained,
    the generation becomes blocked: later handoffs and STOP acknowledgment are refused.
    """

    def __init__(
        self,
        generation: str,
        *,
        handoff_timeout_seconds: float = 10.0,
        drain_timeout_seconds: float = 1.0,
        generation_is_active: _GenerationCheck | None = None,
    ) -> None:
        if not isinstance(generation, str) or not generation:
            raise ValueError("generation must be non-empty text")
        if not 0 < handoff_timeout_seconds <= 60:
            raise ValueError("handoff timeout must be greater than 0 and at most 60 seconds")
        if not 0 < drain_timeout_seconds <= 10:
            raise ValueError("drain timeout must be greater than 0 and at most 10 seconds")
        self._generation = generation
        self._handoff_timeout = handoff_timeout_seconds
        self._drain_timeout = drain_timeout_seconds
        self._generation_is_active = generation_is_active
        self._lock = asyncio.Lock()
        self._stopping = False
        self._blocked = False

    async def handoff(
        self,
        generation: str,
        invocation_key: ProviderInvocationKey,
        mark_dispatched: _Marker,
        submit: _Action,
    ) -> DispatchHandoffResult:
        async with self._lock:
            if not await self._may_dispatch(generation):
                return DispatchHandoffResult(
                    status="NOT_STARTED", detail="generation is stopping or no longer current"
                )
            try:
                await mark_dispatched()
            except BaseException:
                self._blocked = True
                raise

            pending: asyncio.Future[Any] = asyncio.ensure_future(submit())
            try:
                done, _ = await asyncio.wait(
                    {pending}, timeout=self._handoff_timeout, return_when=asyncio.FIRST_COMPLETED
                )
            except asyncio.CancelledError:
                drained = await self._cancel_and_drain(pending)
                if not drained:
                    self._blocked = True
                raise
            if not done:
                drained = await self._cancel_and_drain(pending)
                if not drained:
                    self._blocked = True
                return DispatchHandoffResult(
                    status="AMBIGUOUS",
                    detail=(
                        "provider request handoff timed out"
                        if drained
                        else "provider request send did not drain after timeout"
                    ),
                )
            try:
                return DispatchHandoffResult(status="ACKNOWLEDGED", value=pending.result())
            except DispatchNotStarted as error:
                return DispatchHandoffResult(status="NOT_STARTED", detail=str(error))
            except BaseException as error:
                return DispatchHandoffResult(
                    status="AMBIGUOUS",
                    detail=f"provider request handoff failed ({type(error).__name__})",
                )

    async def stop(self, generation: str, durable_stop_commit: _StopCommit) -> None:
        """Commit STOPPING while holding the same fence used for every request handoff."""
        async with self._lock:
            self._require_generation(generation)
            if self._blocked:
                raise DispatchFenceBlocked("provider handoff did not drain")
            try:
                await durable_stop_commit()
            except BaseException:
                self._blocked = True
                raise
            self._stopping = True

    async def _may_dispatch(self, generation: str) -> bool:
        if generation != self._generation or self._stopping or self._blocked:
            return False
        if self._generation_is_active is None:
            return True
        try:
            return await self._generation_is_active(generation)
        except Exception:
            return False

    def _require_generation(self, generation: str) -> None:
        if generation != self._generation:
            raise DispatchFenceBlocked("STOP belongs to another owner generation")

    async def _cancel_and_drain(self, pending: asyncio.Future[Any]) -> bool:
        if not pending.done():
            pending.cancel()
        done, _ = await asyncio.wait({pending}, timeout=self._drain_timeout)
        return bool(done)


__all__ = ["DispatchHandoffPort", "GenerationDispatchHandoff"]
