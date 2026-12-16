"""Async token bucket with an explicit penalty window for 429 responses."""

import asyncio
import time
from collections.abc import Awaitable, Callable

# Tolerance for float rounding, so a wait never degenerates into endless tiny sleeps.
_EPSILON = 1e-9


class TokenBucket:
    def __init__(
        self,
        rate: float,
        capacity: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if rate <= 0:
            raise ValueError("rate must be positive")
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._rate = rate
        self._capacity = float(capacity)
        self._clock = clock
        self._sleep = sleep
        self._tokens = float(capacity)
        self._updated = clock()
        self._blocked_until = float("-inf")
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait for one token. Callers are served in arrival order."""
        async with self._lock:
            while True:
                now = self._clock()
                # Re-read after every sleep: penalize() may have been called meanwhile.
                blocked_for = self._blocked_until - now
                if blocked_for > _EPSILON:
                    await self._sleep(blocked_for)
                    continue
                self._refill(now)
                if self._tokens >= 1 - _EPSILON:
                    self._tokens = max(0.0, self._tokens - 1)
                    return
                await self._sleep((1 - self._tokens) / self._rate)

    def penalize(self, seconds: float) -> None:
        """Empty the bucket and block every caller for `seconds`."""
        self._blocked_until = max(self._blocked_until, self._clock() + seconds)
        self._tokens = 0.0
        # Refilling resumes only once the block has ended.
        self._updated = self._blocked_until

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._updated)
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
        self._updated = max(self._updated, now)
