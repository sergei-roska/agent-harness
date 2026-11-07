"""Generation-scoped process-use exclusion and monotonic launch admission closure."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class ProductProcessUseGateError(Exception):
    """The process-use gate or lease does not match its active generation state."""


class ProductProcessUseLease:
    """One exclusive Task-or-quota process-use lifetime for a generation."""

    def __init__(self, gate: ProductProcessUseGate, generation: str) -> None:
        self._gate = gate
        self.generation = generation

    @asynccontextmanager
    async def admission(self, generation: str) -> AsyncIterator[None]:
        """Hold the short intent/readback/spawn-admission critical section only."""
        self._gate._check_generation(generation)
        await self._gate._admission_lock.acquire()
        try:
            if self._gate._active_lease is not self:
                raise ProductProcessUseGateError("process-use lease is no longer active")
            if self._gate._admission_closed:
                raise ProductProcessUseGateError("process-use admission is closed")
            self._gate._admission_lease = self
            try:
                yield
            finally:
                self._gate._admission_lease = None
        finally:
            self._gate._admission_lock.release()


class ProductProcessUseGate:
    """Serialize process-use lifetimes and close spawn admission for one generation."""

    def __init__(self, generation: str) -> None:
        if not isinstance(generation, str) or not generation:
            raise ProductProcessUseGateError("a generation identity is required")
        self.generation = generation
        self._lifetime_lock = asyncio.Lock()
        self._admission_lock = asyncio.Lock()
        self._admission_closed = False
        self._active_lease: ProductProcessUseLease | None = None
        self._admission_lease: ProductProcessUseLease | None = None

    @property
    def admission_closed(self) -> bool:
        return self._admission_closed

    def _check_generation(self, generation: str) -> None:
        if generation != self.generation:
            raise ProductProcessUseGateError("generation identity does not match the gate")

    async def acquire(self, generation: str) -> ProductProcessUseLease:
        """Acquire the exclusive process-use lifetime lease for Task or quota work."""
        self._check_generation(generation)
        await self._lifetime_lock.acquire()
        if self._admission_closed:
            self._lifetime_lock.release()
            raise ProductProcessUseGateError("process-use admission is closed")
        lease = ProductProcessUseLease(self, generation)
        self._active_lease = lease
        return lease

    def release(self, lease: ProductProcessUseLease) -> None:
        """Release exactly the active lease; reject duplicate and foreign releases."""
        if (
            not isinstance(lease, ProductProcessUseLease)
            or lease._gate is not self
            or self._active_lease is not lease
        ):
            raise ProductProcessUseGateError("process-use lease is not active on this gate")
        if self._admission_lease is lease:
            raise ProductProcessUseGateError("cannot release a lease during admission")
        self._active_lease = None
        self._lifetime_lock.release()

    @asynccontextmanager
    async def use(self, generation: str) -> AsyncIterator[ProductProcessUseLease]:
        """Acquire a lease and guarantee release on success, error, or cancellation."""
        lease = await self.acquire(generation)
        try:
            yield lease
        finally:
            self.release(lease)

    async def close_admission(self, generation: str) -> None:
        """Monotonically close spawn admission without waiting for a lifetime lease."""
        self._check_generation(generation)
        await self._admission_lock.acquire()
        try:
            self._admission_closed = True
        finally:
            self._admission_lock.release()
