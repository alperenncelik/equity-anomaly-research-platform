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

import requests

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


def test_eodhd_fundamentals_history_normalizes_and_joins():
    """get_fundamentals_history joins quarterly income + balance by period end,
    maps EODHD camelCase to native floats, ascending by period end, and marks a
    missing/placeholder filing_date as a proxy candidate (never fabricated)."""
    from connectors.eodhd_connector import EODHDClient

    payload = {
        "Financials": {
            "Income_Statement": {
                "quarterly": {
                    "2023-06-30": {
                        "date": "2023-06-30",
                        "filing_date": "2023-08-04",
                        "totalRevenue": "1000",
                        "costOfRevenue": "600",
                        "grossProfit": "400",
                    },
                    "2023-03-31": {
                        "date": "2023-03-31",
                        "filing_date": "0000-00-00",  # placeholder → missing
                        "totalRevenue": "900",
                        "costOfRevenue": "550",
                        "grossProfit": None,
                    },
                }
            },
            "Balance_Sheet": {
                "quarterly": {
                    "2023-06-30": {
                        "date": "2023-06-30",
                        "filing_date": "2023-08-04",
                        "totalAssets": "5000",
                        "commonStockSharesOutstanding": "2000",
                    },
                    "2023-03-31": {
                        "date": "2023-03-31",
                        "totalAssets": "4800",
                        "commonStockSharesOutstanding": "1990",
                    },
                }
            },
        }
    }

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class FakeSession:
        def get(self, url, timeout=None):
            return FakeResp()

    rows = EODHDClient(api_key="x", session=FakeSession()).get_fundamentals_history("ZZZ")
    ok = [r["period_end_date"] for r in rows] == ["2023-03-31", "2023-06-30"]  # ascending
    q2 = rows[1]
    ok &= q2["filing_date"] == "2023-08-04" and q2["filing_date_missing"] is False
    ok &= q2["total_revenue"] == 1000.0 and q2["cost_of_revenue"] == 600.0
    ok &= q2["gross_profit"] == 400.0 and q2["total_assets"] == 5000.0
    ok &= q2["shares_outstanding"] == 2000.0
    q1 = rows[0]  # placeholder filing_date → missing, gross_profit absent → None
    ok &= q1["filing_date"] is None and q1["filing_date_missing"] is True
    ok &= q1["gross_profit"] is None and type(q1["total_revenue"]) is float
    check("eodhd_fundamentals_history_normalizes_and_joins", ok, f"rows={rows}")


def test_eodhd_fundamentals_history_extracts_cbop_fields():
    """ADDITIVE: get_fundamentals_history also extracts the CbOP inputs (SG&A, R&D +
    working-capital flow items) when EODHD provides them, as native floats -- and marks
    ABSENT line items (prepaid, accrued, current deferred revenue here) as None, never
    fabricated. The original 5 fields are unchanged."""
    from connectors.eodhd_connector import EODHDClient

    payload = {
        "Financials": {
            "Income_Statement": {
                "quarterly": {
                    "2023-06-30": {
                        "date": "2023-06-30",
                        "filing_date": "2023-08-04",
                        "totalRevenue": "1000",
                        "costOfRevenue": "600",
                        "grossProfit": "400",
                        "sellingGeneralAdministrative": "150",
                        "researchDevelopment": "50",
                    }
                }
            },
            "Balance_Sheet": {
                "quarterly": {
                    "2023-06-30": {
                        "date": "2023-06-30",
                        "filing_date": "2023-08-04",
                        "totalAssets": "5000",
                        "commonStockSharesOutstanding": "2000",
                        "netReceivables": "300",
                        "inventory": "200",
                        "accountsPayable": "180",
                        "deferredLongTermLiab": "40",
                        # prepaidExpenses / accruedExpenses / deferredRevenue ABSENT
                    }
                }
            },
        }
    }

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class FakeSession:
        def get(self, url, timeout=None):
            return FakeResp()

    rows = EODHDClient(api_key="x", session=FakeSession()).get_fundamentals_history("ZZZ")
    r = rows[0]
    ok = r["total_revenue"] == 1000.0 and r["cost_of_revenue"] == 600.0  # originals intact
    # present CbOP inputs -> native floats
    ok &= r["sga"] == 150.0 and r["research_development"] == 50.0
    ok &= r["net_receivables"] == 300.0 and r["inventory"] == 200.0
    ok &= r["accounts_payable"] == 180.0 and r["deferred_revenue_long_term"] == 40.0
    ok &= type(r["sga"]) is float
    # absent CbOP inputs -> None (missing, never fabricated)
    ok &= r["prepaid_expenses"] is None and r["accrued_expenses"] is None
    ok &= r["deferred_revenue_current"] is None
    check("eodhd_fundamentals_history_extracts_cbop_fields", ok, f"row={r}")


def test_eodhd_fundamentals_raw_returns_payload_and_degrades():
    """get_fundamentals_raw returns the full payload for key enumeration, and degrades
    to {} on error (never fabricated)."""
    from connectors.eodhd_connector import EODHDClient

    payload = {"Financials": {"Balance_Sheet": {"quarterly": {"2023-06-30": {"netReceivables": "1"}}}}}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    class OkSession:
        def get(self, url, timeout=None):
            return FakeResp()

    class BoomSession:
        def get(self, url, timeout=None):
            raise ValueError("bad json")

    got = EODHDClient(api_key="x", session=OkSession()).get_fundamentals_raw("ZZZ")
    ok = got == payload
    ok &= EODHDClient(api_key="x", session=BoomSession()).get_fundamentals_raw("ZZZ") == {}
    ok &= EODHDClient(api_key="", session=OkSession()).get_fundamentals_raw("ZZZ") == {}  # no key
    check("eodhd_fundamentals_raw_returns_payload_and_degrades", ok, f"got={got}")


def test_eodhd_fundamentals_history_missing_sections_returns_empty():
    """No quarterly Financials sections (endpoint not in plan) → [] (no fabrication)."""
    from connectors.eodhd_connector import EODHDClient

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"General": {"Sector": "Tech"}}  # no Financials block

    class FakeSession:
        def get(self, url, timeout=None):
            return FakeResp()

    rows = EODHDClient(api_key="x", session=FakeSession()).get_fundamentals_history("ZZZ")
    check("eodhd_fundamentals_history_missing_sections_returns_empty", rows == [], f"rows={rows}")


def test_eodhd_fundamentals_history_http_error_returns_empty():
    """HTTP error degrades to [] (logged, never raised)."""
    from connectors.eodhd_connector import EODHDClient

    class FakeSession:
        def get(self, url, timeout=None):
            raise requests.exceptions.ConnectionError("boom")

    rows = EODHDClient(api_key="x", session=FakeSession()).get_fundamentals_history("ZZZ")
    check("eodhd_fundamentals_history_http_error_returns_empty", rows == [], f"rows={rows}")


# ── 10. Polygon transient-failure retry with backoff (network-free) ──────────


class _FlakySession:
    """Session whose .get raises a transient exception the first `fail_times` calls,
    then returns a good response. Records call count + the (fake) sleeps it caused."""

    def __init__(self, fail_times: int, exc: Exception, results_payload=None):
        self.fail_times = fail_times
        self.exc = exc
        self.calls = 0
        self.results_payload = results_payload or {"results": [{"c": 1.0}, {"c": 2.0}, {"c": 3.0}]}

    def get(self, url, timeout=None):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.exc

        payload = self.results_payload

        class _Resp:
            def raise_for_status(self_inner):
                pass

            def json(self_inner):
                return payload

        return _Resp()


def test_polygon_retry_recovers_after_transient_timeouts():
    """Two ReadTimeouts then success → the data is returned (NOT a crash), and the
    backoff sleeps were 1s then 2s (exponential). No real sleeping (sleep injected)."""
    from connectors.polygon_connector import PolygonClient

    slept: list[float] = []
    sess = _FlakySession(fail_times=2, exc=requests.exceptions.ReadTimeout("boom"))
    client = PolygonClient(
        api_key="x", session=sess, backoff_sec=1.0, sleep=lambda d: slept.append(d)
    )
    out = client.get_closes("AAA", lookback_days=3)
    check(
        "polygon_retry_recovers",
        out == [1.0, 2.0, 3.0] and sess.calls == 3,
        f"out={out} calls={sess.calls}",
    )
    check("polygon_retry_backoff_1_2", slept == [1.0, 2.0], f"slept={slept}")


def test_polygon_retry_exhausts_then_raises():
    """A PERMANENT ConnectionError still raises RuntimeError after all attempts
    (5 = 1 + 4 retries), so the caller isn't silently handed fabricated data."""
    from connectors.polygon_connector import PolygonClient

    slept: list[float] = []
    sess = _FlakySession(fail_times=999, exc=requests.exceptions.ConnectionError("down"))
    client = PolygonClient(
        api_key="x", session=sess, backoff_sec=1.0, sleep=lambda d: slept.append(d)
    )
    raised = False
    try:
        client.get_closes_asof("AAA", "2023-03-15", lookback_days=3)
    except RuntimeError:
        raised = True
    check(
        "polygon_retry_exhausts_raises",
        raised and sess.calls == 5 and slept == [1.0, 2.0, 4.0, 8.0],
        f"raised={raised} calls={sess.calls} slept={slept}",
    )


def test_polygon_http_error_not_retried():
    """A 4xx/5xx (HTTPError) is NOT transient — it must raise immediately, no retry,
    no wasted backoff (a bad key or rate-limit won't fix itself on retry)."""
    from connectors.polygon_connector import PolygonClient

    class _HttpErrResp:
        status_code = 403
        text = "forbidden"

        def raise_for_status(self):
            raise requests.exceptions.HTTPError(response=self)

        def json(self):
            return {}

    class _Session:
        def __init__(self):
            self.calls = 0

        def get(self, url, timeout=None):
            self.calls += 1
            return _HttpErrResp()

    slept: list[float] = []
    sess = _Session()
    client = PolygonClient(api_key="x", session=sess, sleep=lambda d: slept.append(d))
    raised = False
    try:
        client.get_closes("AAA", 3)
    except RuntimeError:
        raised = True
    check(
        "polygon_http_error_no_retry",
        raised and sess.calls == 1 and slept == [],
        f"raised={raised} calls={sess.calls} slept={slept}",
    )


if __name__ == "__main__":
    test_ttl()
    test_eodhd_fundamentals_sector()
    test_eodhd_fundamentals_history_normalizes_and_joins()
    test_eodhd_fundamentals_history_extracts_cbop_fields()
    test_eodhd_fundamentals_raw_returns_payload_and_degrades()
    test_eodhd_fundamentals_history_missing_sections_returns_empty()
    test_eodhd_fundamentals_history_http_error_returns_empty()
    test_polygon_retry_recovers_after_transient_timeouts()
    test_polygon_retry_exhausts_then_raises()
    test_polygon_http_error_not_retried()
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
