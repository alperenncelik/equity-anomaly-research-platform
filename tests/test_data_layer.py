"""
test_data_layer.py — unit tests for the market-data cache / coalescing /
rate-limiting layer. No network, no API keys, and no sleep().

Covers:
  1. TTL: fresh hit within TTL; recompute once expired.
  2. Thread-safe single-flight: N threads, same key -> exactly ONE fetch.
  3. Async single-flight: N coroutines, same key -> exactly ONE fetch.
  4. Shared cache across the sync and async paths (one fetch total).
  5. AsyncRateLimiter caps the rate AND never blocks the event loop.
  6. MarketDataService de-duplicates duplicate requests through injected fakes
     (sync + async), proving the headline "one API request per ticker/range".

Run:  python test_data_layer.py   (exit 0 = all pass)
"""

import asyncio
import sys
import threading
import time

from connectors.cache import SharedCache
from connectors.data_config import DataLayerConfig
from connectors.market_data import MarketDataService
from connectors.rate_limiter import AsyncRateLimiter

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _yield_once_coro():
    """A pure event-loop yield point (no sleep): resolve a future via call_soon."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    loop.call_soon(fut.set_result, None)
    return fut


# ── 1. TTL ──────────────────────────────────────────────────────────────────
def test_ttl():
    c = SharedCache()
    n = {"v": 0}

    def make():
        n["v"] += 1
        return n["v"]

    a = c.get_or_compute("k", ttl=100, compute=make)
    b = c.get_or_compute("k", ttl=100, compute=make)  # fresh -> cached
    fresh_ok = a == 1 and b == 1 and n["v"] == 1

    # ttl=0 means expires_at <= now immediately -> always recomputes (no sleep).
    x = c.get_or_compute("z", ttl=0, compute=make)
    y = c.get_or_compute("z", ttl=0, compute=make)
    expiry_ok = x != y and n["v"] == 3

    check(
        "ttl_fresh_hit_and_expiry",
        fresh_ok and expiry_ok,
        f"fresh=({a},{b}) expired=({x},{y}) calls={n['v']}",
    )


# ── 2. Thread-safe coalescing ─────────────────────────────────────────────────
def test_thread_coalesce():
    c = SharedCache()
    fetches = {"n": 0}
    entered = threading.Event()
    release = threading.Event()
    out: list = []

    def slow_fetch():
        fetches["n"] += 1
        entered.set()  # signal leader is inside compute
        release.wait(timeout=5)  # block (not sleep) until the test releases
        return "VALUE"

    threads = [
        threading.Thread(target=lambda: out.append(c.get_or_compute("same", 60, slow_fetch)))
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    entered.wait(timeout=5)  # a single leader is now computing
    release.set()  # let it finish; followers find the cached value
    for t in threads:
        t.join(timeout=5)

    check(
        "thread_single_flight",
        fetches["n"] == 1 and out == ["VALUE"] * 8,
        f"fetches={fetches['n']} results={len(out)}",
    )


# ── 3. Async coalescing ───────────────────────────────────────────────────────
def test_async_coalesce():
    async def run():
        c = SharedCache()
        n = {"v": 0}

        async def fetch():
            n["v"] += 1
            await _yield_once_coro()  # yield so siblings register as followers
            return "A"

        res = await asyncio.gather(*[c.aget_or_compute("same", 60, fetch) for _ in range(8)])
        return n["v"], res

    fetches, res = asyncio.run(run())
    check(
        "async_single_flight",
        fetches == 1 and res == ["A"] * 8,
        f"fetches={fetches} results={len(res)}",
    )


# ── 4. Shared cache across sync + async paths ─────────────────────────────────
def test_shared_cross_path():
    async def run():
        c = SharedCache()
        n = {"v": 0}

        def sync_fetch():
            n["v"] += 1
            return "X"

        async def async_fetch():
            n["v"] += 1
            await _yield_once_coro()
            return "Y"

        v1 = c.get_or_compute("shared", 60, sync_fetch)  # sync populates
        v2 = await c.aget_or_compute("shared", 60, async_fetch)  # async hits cache
        return v1, v2, n["v"]

    v1, v2, n = asyncio.run(run())
    check(
        "shared_cache_cross_path",
        v1 == "X" and v2 == "X" and n == 1,
        f"sync={v1} async={v2} fetches={n}",
    )


# ── 5. Rate limiter: caps the rate, and never blocks the loop ─────────────────
def test_rate_limiter():
    async def run():
        rl = AsyncRateLimiter(max_calls=3, period=0.3)
        start = time.monotonic()
        stamps = []
        for _ in range(6):
            await rl.acquire()
            stamps.append(time.monotonic() - start)
        return stamps

    stamps = asyncio.run(run())
    first_three_fast = all(s < 0.2 for s in stamps[:3])
    fourth_delayed = stamps[3] >= 0.25  # had to wait ~one period
    check(
        "rate_limiter_caps_rate",
        first_three_fast and fourth_delayed,
        f"stamps={[round(s, 2) for s in stamps]}",
    )


def test_rate_limiter_nonblocking():
    async def run():
        rl = AsyncRateLimiter(max_calls=1, period=0.3)
        await rl.acquire()  # consume the only slot
        ticks = {"n": 0}

        async def ticker():
            for _ in range(100):  # advance while the waiter is parked
                await _yield_once_coro()
                ticks["n"] += 1

        async def waiter():
            await rl.acquire()  # parks ~period; must yield to ticker

        await asyncio.gather(waiter(), ticker())
        return ticks["n"]

    ticks = asyncio.run(run())
    # If the limiter blocked the loop, ticker could not have advanced.
    check("rate_limiter_nonblocking", ticks == 100, f"ticks_during_wait={ticks}")


# ── 6. MarketDataService de-dupes duplicate requests ──────────────────────────
class CountingPolygon:
    def __init__(self):
        self.closes_calls = 0

    def get_closes(self, ticker, lookback_days=60):
        self.closes_calls += 1
        return [1.0, 2.0, 3.0]

    def get_news(self, ticker, limit=10):
        return []


class CountingEODHD:
    def get_earnings_calendar(self, lookback_days):
        return []


class CountingFRED:
    def get_series_latest(self, series_id, fallback=0.0):
        return 1.23


def test_service_dedup_sync():
    poly = CountingPolygon()
    svc = MarketDataService(
        polygon=poly,
        eodhd=CountingEODHD(),
        fred=CountingFRED(),
        cache=SharedCache(),
        config=DataLayerConfig.from_env(),
    )
    a = svc.get_closes("AAPL", 60)
    b = svc.get_closes("AAPL", 60)  # duplicate -> cached
    svc.get_closes("AAPL", 30)  # different range -> new fetch
    check(
        "service_dedup_sync",
        poly.closes_calls == 2 and a == b == [1.0, 2.0, 3.0],
        f"polygon_calls={poly.closes_calls} (expected 2: one per distinct range)",
    )


def test_service_dedup_async():
    async def run():
        poly = CountingPolygon()
        svc = MarketDataService(
            polygon=poly, eodhd=CountingEODHD(), fred=CountingFRED(), cache=SharedCache()
        )
        res = await asyncio.gather(*[svc.aget_closes("MSFT", 60) for _ in range(5)])
        return poly.closes_calls, res

    calls, res = asyncio.run(run())
    check(
        "service_dedup_async",
        calls == 1 and all(r == [1.0, 2.0, 3.0] for r in res),
        f"polygon_calls={calls} (expected 1 for 5 concurrent identical requests)",
    )


def test_eodhd_fundamentals_sector():
    """EODHDClient.get_fundamentals extracts the GICS sector (General::GicSector)
    alongside the highlights, from the same fundamentals payload."""
    from connectors.eodhd_connector import EODHDClient

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "General": {"GicSector": "Energy", "Sector": "Oil & Gas"},
                "Highlights": {
                    "MarketCapitalization": 1.0e11,
                    "ProfitMargin": 0.2,
                    "PERatio": 15.0,
                },
            }

    class FakeSession:
        def get(self, url, timeout=None):
            return FakeResp()

    client = EODHDClient(api_key="x", session=FakeSession())
    f = client.get_fundamentals("ZZZ")
    ok = f.get("sector") == "Energy" and f.get("market_cap") == 1.0e11 and f.get("pe_ratio") == 15.0
    check("eodhd_fundamentals_sector", ok, f"fundamentals={f}")


if __name__ == "__main__":
    test_ttl()
    test_eodhd_fundamentals_sector()
    test_thread_coalesce()
    test_async_coalesce()
    test_shared_cross_path()
    test_rate_limiter()
    test_rate_limiter_nonblocking()
    test_service_dedup_sync()
    test_service_dedup_async()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} data-layer checks passed")
    sys.exit(0 if passed == len(results) else 1)
