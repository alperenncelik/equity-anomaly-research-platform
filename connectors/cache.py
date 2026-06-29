"""
connectors/cache.py

Shared, TTL-based market-data cache with single-flight request coalescing.

One process-wide SharedCache instance (get_shared_cache()) backs the whole data
layer. It is BOTH:

  * thread-safe — the synchronous strategy path (strategies_node) hits it from
                  APScheduler worker threads.
  * async-safe  — any coroutine hits it via the aget_or_compute() method.

Single-flight / coalescing
--------------------------
If several callers ask for the SAME key while it is being fetched, exactly ONE
upstream fetch runs; the others wait and receive that same result. This is what
guarantees "one API request per ticker/date range" under concurrency:

  * sync waiters  block on a per-key threading.Lock,
  * async waiters await a per-key asyncio.Future.

Both paradigms share the same stored values, so a value fetched by either path
is a cache hit for the other (the design assumes a single event loop, which is
how this app runs its async code).

No sleep() / no busy-wait anywhere: waiters park on a lock or a future and are
woken by the runtime when the in-flight fetch completes.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Awaitable, Callable, Hashable

log = logging.getLogger(__name__)

_MISS = object()  # sentinel distinct from any cacheable value (incl. None)


class SharedCache:
    def __init__(self) -> None:
        self._store: dict[Hashable, tuple[Any, float]] = {}      # key -> (value, expires_at monotonic)
        self._meta_lock = threading.Lock()                       # guards _store + registries; held only briefly
        self._key_locks: dict[Hashable, threading.Lock] = {}     # per-key sync single-flight
        self._inflight: dict[Hashable, "asyncio.Future"] = {}    # per-key async single-flight
        self._hits = 0
        self._misses = 0

    # ── low-level store access ───────────────────────────────────────────────
    def _peek_nolock(self, key: Hashable, now: float) -> Any:
        """Return the live value for key, or _MISS. Caller must hold _meta_lock."""
        entry = self._store.get(key, _MISS)
        if entry is _MISS:
            return _MISS
        value, expires_at = entry
        if expires_at <= now:
            self._store.pop(key, None)  # lazily evict expired entry
            return _MISS
        return value

    def _peek(self, key: Hashable) -> Any:
        with self._meta_lock:
            return self._peek_nolock(key, time.monotonic())

    def _store_value(self, key: Hashable, value: Any, ttl: float) -> None:
        with self._meta_lock:
            self._store[key] = (value, time.monotonic() + max(0.0, ttl))

    # ── sync, thread-safe, coalescing ────────────────────────────────────────
    def get_or_compute(self, key: Hashable, ttl: float, compute: Callable[[], Any]) -> Any:
        """Return the cached value for key, else run compute() exactly once
        (even if many threads race on the same key) and cache its result."""
        value = self._peek(key)
        if value is not _MISS:
            with self._meta_lock:
                self._hits += 1
            return value

        # Serialize fetchers of THIS key on a per-key lock so only one runs.
        with self._meta_lock:
            key_lock = self._key_locks.setdefault(key, threading.Lock())

        with key_lock:
            # A peer may have filled the cache while we waited for the lock.
            value = self._peek(key)
            if value is not _MISS:
                with self._meta_lock:
                    self._hits += 1
                return value

            with self._meta_lock:
                self._misses += 1
            value = compute()
            self._store_value(key, value, ttl)
            # Drop the per-key lock; late arrivals will hit the cache directly.
            with self._meta_lock:
                self._key_locks.pop(key, None)
        return value

    # ── async, coalescing ────────────────────────────────────────────────────
    async def aget_or_compute(
        self, key: Hashable, ttl: float, acompute: Callable[[], Awaitable[Any]]
    ) -> Any:
        """Async counterpart of get_or_compute. Concurrent coroutines requesting
        the same key share a single in-flight fetch via a per-key Future."""
        loop = asyncio.get_running_loop()
        while True:
            with self._meta_lock:
                now = time.monotonic()
                value = self._peek_nolock(key, now)
                if value is not _MISS:
                    self._hits += 1
                    return value
                fut = self._inflight.get(key)
                if fut is None:
                    fut = loop.create_future()
                    self._inflight[key] = fut
                    self._misses += 1
                    leader = True
                else:
                    leader = False

            if not leader:
                # Follower: wait for the leader's fetch, then return its result.
                return await fut

            # Leader: run the single upstream fetch.
            try:
                value = await acompute()
            except BaseException as exc:
                with self._meta_lock:
                    self._inflight.pop(key, None)
                if not fut.done():
                    fut.set_exception(exc)
                raise
            self._store_value(key, value, ttl)
            with self._meta_lock:
                self._inflight.pop(key, None)
            if not fut.done():
                fut.set_result(value)
            return value

    # ── maintenance / introspection ──────────────────────────────────────────
    def invalidate(self, key: Hashable) -> None:
        with self._meta_lock:
            self._store.pop(key, None)

    def clear(self) -> None:
        with self._meta_lock:
            self._store.clear()
            self._key_locks.clear()
            self._inflight.clear()

    def stats(self) -> dict[str, int]:
        with self._meta_lock:
            return {"hits": self._hits, "misses": self._misses, "size": len(self._store)}


# ── Shared singleton ───────────────────────────────────────────────────────────
# One cache (and therefore one set of de-duplicated fetches) for the whole
# process. MarketDataService uses this unless a cache is explicitly injected.

_default_cache: SharedCache | None = None
_default_cache_lock = threading.Lock()


def get_shared_cache() -> SharedCache:
    """Return the process-wide SharedCache, building it on first use."""
    global _default_cache
    if _default_cache is None:
        with _default_cache_lock:
            if _default_cache is None:
                _default_cache = SharedCache()
                log.info("[cache] Initialized shared market-data cache")
    return _default_cache
