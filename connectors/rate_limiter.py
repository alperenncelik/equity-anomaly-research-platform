"""
connectors/rate_limiter.py

Async, sliding-window rate limiter — fair (FIFO) and strictly NON-BLOCKING.

Caps upstream calls to `max_calls` per `period` seconds (e.g. Polygon's free
tier = 5 calls / 60 s). When the window is full, a waiter does NOT sleep and
does NOT busy-wait: it parks on a Future that the event loop resolves via
loop.call_later() exactly when the next slot frees up. The event loop stays
fully responsive and no sleep() of any kind is used.

Usage:
    limiter = AsyncRateLimiter(max_calls=5, period=60)
    async with limiter:
        ... do the rate-limited call ...
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

__all__ = ["AsyncRateLimiter"]


def _resolve(fut: "asyncio.Future") -> None:
    if not fut.done():
        fut.set_result(None)


class AsyncRateLimiter:
    def __init__(self, max_calls: int, period: float) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be >= 1")
        if period <= 0:
            raise ValueError("period must be > 0")
        self.max_calls = int(max_calls)
        self.period = float(period)
        self._grants: deque[float] = deque()   # monotonic timestamps of recent grants
        self._lock = asyncio.Lock()            # serialize acquirers → FIFO fairness, no herd

    async def acquire(self) -> None:
        # Holding the lock across the wait serializes waiters into FIFO order and
        # prevents a thundering herd when a slot opens.
        async with self._lock:
            while True:
                now = time.monotonic()
                cutoff = now - self.period
                while self._grants and self._grants[0] <= cutoff:
                    self._grants.popleft()

                if len(self._grants) < self.max_calls:
                    self._grants.append(now)
                    return

                # Window full → park until the oldest grant ages out of it.
                wait = self._grants[0] + self.period - now
                loop = asyncio.get_running_loop()
                fut = loop.create_future()
                handle = loop.call_later(max(0.0, wait), _resolve, fut)  # NOT sleep()
                try:
                    await fut
                finally:
                    handle.cancel()
                # Re-validate the window on the next loop iteration.

    async def __aenter__(self) -> "AsyncRateLimiter":
        await self.acquire()
        return self

    async def __aexit__(self, *exc) -> bool:
        return False
