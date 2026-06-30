"""
test_backtest.py — OFFLINE backtest engine tests, network-free.

Covers:
  * point-in-time data access (Polygon get_closes_asof URL/slice; MarketDataService
    date-keyed cache so backtest days never collide),
  * NO LOOK-AHEAD: extending the future never changes a past day's equity/trades,
  * a known synthetic cointegrated pair produces the expected entry/exit + P&L,
  * transaction costs reduce net vs gross,
  * headline metrics are wired through analytics/ (not reimplemented).

The engine tests PIN the hedge ratio (beta=1, spread=a-b) and half-life so the
synthetic spread is exactly controllable — the regression/half-life math itself is
already covered by tests/test_strategy_layer.py. Everything else (entry/exit,
sizing, fills, costs, metrics wiring) is the real engine code.
"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta

import numpy as np

import backtest.signals as bsig
from analytics import metrics as M
from backtest.costs import CostModel
from backtest.engine import PairsBacktester, business_days
from config.settings import Settings
from connectors.cache import SharedCache
from connectors.market_data import MarketDataService

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── synthetic fixtures ────────────────────────────────────────────────────────


def _bdays(start: date, n: int) -> list[date]:
    out: list[date] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class _FakePolygon:
    """As-of provider backed by an in-memory {ticker: [(date, price)]} history.
    Returns ONLY closes dated on/before end_date — point-in-time by construction —
    and records every (ticker, end_date) it is asked for."""

    def __init__(self, history: dict[str, list[tuple[date, float]]]):
        self.history = history
        self.calls: list[tuple[str, date, int]] = []

    def get_closes_asof(self, ticker, end_date, lookback_days: int = 60):
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
        self.calls.append((ticker, end, lookback_days))
        closes = [p for (d, p) in self.history.get(ticker, []) if d <= end]
        return closes[-lookback_days:]

    def get_closes(self, ticker, lookback_days: int = 60):  # unused by backtest
        return [p for (_, p) in self.history.get(ticker, [])][-lookback_days:]

    def get_news(self, ticker, limit: int = 10):
        return []


def _synthetic_history(n: int = 70):
    """AAA flat at 100; BBB = 100 - spread, where spread is a mean-reverting OU
    series that is ZERO until a single +4 shock at t=50 then decays. With the
    hedge ratio pinned to 1, recovered spread == this series exactly, so |z| stays
    < entry until the shock (entry, SHORT spread) and reverts to |z| <= exit a few
    days later (mean-reversion exit) — a known, profitable round-trip."""
    dates = _bdays(date(2023, 1, 2), n)
    a = [100.0] * n
    s = [0.0] * n
    for t in range(1, n):
        shock = 4.0 if t == 50 else 0.0
        s[t] = 0.7 * s[t - 1] + shock
    b = [a[t] - s[t] for t in range(n)]
    spy = [400.0 + 0.3 * t + 5.0 * float(np.sin(t / 6.0)) for t in range(n)]
    history = {
        "AAA": list(zip(dates, a)),
        "BBB": list(zip(dates, b)),
        "SPY": list(zip(dates, spy)),
    }
    return dates, history


def _settings() -> Settings:
    s = Settings()
    s.pairs_formation_days = 30
    s.pairs_zscore_days = 10
    s.pairs_min_observations = 20
    s.pairs_z_entry = 2.0
    s.pairs_z_exit = 0.5
    s.backtest_initial_capital = 100000.0
    s.backtest_position_notional_pct = 0.10
    s.backtest_max_hold_days = 60
    s.pairs_z_stop = 3.5
    s.risk_max_positions_per_strategy = 10
    return s


def _build(cointegration_pvalue=lambda a, b: 0.01, z_stop=None):
    """A backtester over a single synthetic pair with the hedge math pinned so the
    spread is exactly controllable. cointegration_pvalue defaults to 'always
    cointegrated' (0.01) so the risk overlay's coint re-validation never fires
    spuriously on the flat synthetic legs. Returns (bt, fake, dates, settings)."""
    dates, history = _synthetic_history()
    fake = _FakePolygon(history)
    md = MarketDataService(polygon=fake, cache=SharedCache())
    s = _settings()
    # Pin hedge ratio (beta=1 → spread=a-b) and half-life; isolate engine logic and
    # avoid degenerate polyfit on the flat early spread.
    bsig.CANDIDATE_PAIRS = [("AAA", "BBB")]
    bsig._hedge_ratio_and_spread = lambda a, b: (
        1.0,
        np.asarray(a, dtype=float) - np.asarray(b, dtype=float),
    )
    bsig._half_life = lambda spread: 5.0
    bt = PairsBacktester(
        md,
        s,
        cost_model=CostModel(0.0, 0.0, 10.0, 0.0),
        is_cointegrated=lambda a, b, p: True,
        cointegration_pvalue=cointegration_pvalue,
        z_stop=z_stop,
    )
    return bt, fake, dates, s


# ── 1. cost model ─────────────────────────────────────────────────────────────


def test_cost_model_math():
    cm = CostModel(
        commission_per_share=0.01, commission_bps=1.0, slippage_bps=5.0, min_commission=0.5
    )
    # slippage = 10000 * 5/1e4 = 5.0 ; commission = max(0.5, 100*0.01 + 10000*1/1e4)
    #          = max(0.5, 1.0 + 1.0) = 2.0 ; total = 7.0
    c = cm.fill_cost(10000.0, 100.0)
    # short fill (negative notional/shares) costs the same magnitude
    c_short = cm.fill_cost(-10000.0, -100.0)
    zero = CostModel(0.0, 0.0, 0.0, 0.0).fill_cost(10000.0, 100.0)
    ok = abs(c - 7.0) < 1e-9 and abs(c_short - 7.0) < 1e-9 and zero == 0.0
    check("cost_model_math", ok, f"c={c} c_short={c_short} zero={zero}")


def test_business_days():
    bd = business_days("2023-01-02", "2023-01-09")  # Mon..next Mon
    # weekdays only, inclusive of both ends
    ok = (
        bd[0] == date(2023, 1, 2)
        and bd[-1] == date(2023, 1, 9)
        and all(d.weekday() < 5 for d in bd)
        and len(bd) == 6
    )
    check("business_days", ok, f"n={len(bd)} first={bd[0]} last={bd[-1]}")


# ── 2. point-in-time data access ──────────────────────────────────────────────


def test_polygon_get_closes_asof_url_and_slice():
    from connectors.polygon_connector import PolygonClient

    captured = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"results": [{"c": float(i)} for i in range(1, 11)]}

    class FakeSession:
        def get(self, url, timeout=None):
            captured["url"] = url
            return FakeResp()

    client = PolygonClient(api_key="x", session=FakeSession())
    out = client.get_closes_asof("AAA", "2023-03-15", lookback_days=3)
    url = captured["url"]
    ok = (
        out == [8.0, 9.0, 10.0]  # last 3 of 1..10
        and "/range/1/day/" in url
        and "/2023-03-15?adjusted=true" in url  # the as-of date is the RANGE END
        and "sort=asc" in url
    )
    check("polygon_get_closes_asof_url_and_slice", ok, f"out={out}")


def test_marketdata_asof_date_keyed_cache():
    """The cache key includes the as-of date, so different simulated days are
    distinct entries (no collision) while a repeat of the same day is a hit."""

    class AsofPoly:
        def __init__(self):
            self.calls = 0

        def get_closes_asof(self, ticker, end_date, lookback_days=60):
            self.calls += 1
            d = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
            return [float(d.day)]

        def get_closes(self, ticker, lookback_days=60):
            return []

        def get_news(self, ticker, limit=10):
            return []

    poly = AsofPoly()
    svc = MarketDataService(polygon=poly, cache=SharedCache())
    r1 = svc.get_closes_asof("AAA", "2023-03-10", 5)
    r1b = svc.get_closes_asof("AAA", "2023-03-10", 5)  # repeat → cached
    r2 = svc.get_closes_asof("AAA", "2023-03-11", 5)  # different day → new fetch
    ok = r1 == [10.0] and r1b == [10.0] and r2 == [11.0] and poly.calls == 2
    check("marketdata_asof_date_keyed_cache", ok, f"r1={r1} r2={r2} calls={poly.calls}")


def test_fake_provider_is_point_in_time():
    """Structural no-look-ahead: as-of D returns only bars dated <= D."""
    dates, history = _synthetic_history()
    fake = _FakePolygon(history)
    mid = dates[30]
    got = fake.get_closes_asof("AAA", mid, lookback_days=1000)
    expected = [p for (d, p) in history["AAA"] if d <= mid]
    ok = got == expected and len(got) == 31  # dates[0..30] inclusive
    check("fake_provider_is_point_in_time", ok, f"n={len(got)}")


# ── 3. NO LOOK-AHEAD invariant (the past cannot depend on the future) ─────────


def test_no_lookahead_past_invariant():
    bt, fake, dates, _ = _build()
    mid = dates[57]  # after the shock-driven trade has closed
    full = bt.run(dates[0], dates[-1])
    partial = bt.run(dates[0], mid)

    # every equity point on/before mid is byte-identical whether or not the future exists
    same_equity = all(
        partial.dates[i] == full.dates[i]
        and partial.equity_net[i] == full.equity_net[i]
        and partial.equity_gross[i] == full.equity_gross[i]
        for i in range(len(partial.dates))
    )
    past_full = [t for t in full.round_trips if t["exit_date"] <= mid.isoformat()]
    same_trips = partial.round_trips == past_full
    # the engine never asked the provider for a date beyond the run's end
    no_future_reads = max(c[1] for c in fake.calls) <= dates[-1]
    ok = same_equity and same_trips and no_future_reads
    check(
        "no_lookahead_past_invariant",
        ok,
        f"equity_match={same_equity} trips_match={same_trips} no_future={no_future_reads}",
    )


# ── 4. known synthetic pair → expected entry/exit + P&L ───────────────────────


def test_known_pair_entry_exit_and_pnl():
    bt, _, dates, _ = _build()
    res = bt.run(dates[0], dates[-1])
    ok = len(res.round_trips) == 1
    if ok:
        t = res.round_trips[0]
        # spread shocks UP at t=50 → SHORT the spread; it reverts → positive gross
        ok = (
            t["side"] == "short"
            and t["entry_date"] == dates[50].isoformat()
            and t["gross_pnl"] > 0.0
            and t["exit_reason"] == "mean_reversion"
            and res.equity_net[-1] > res.summary["initial_capital"]
        )
    check(
        "known_pair_entry_exit_and_pnl",
        ok,
        f"trips={len(res.round_trips)} {res.round_trips[:1]}",
    )


# ── 5. costs reduce net vs gross ──────────────────────────────────────────────


def test_costs_reduce_net_vs_gross():
    bt, _, dates, _ = _build()
    res = bt.run(dates[0], dates[-1])
    s = res.summary
    t = res.round_trips[0]
    ok = (
        s["total_costs"] > 0.0
        and s["total_return"] < s["gross"]["total_return"]  # NET worse than GROSS
        and t["pnl"] < t["gross_pnl"]  # per-trade net < gross
        and res.equity_net[-1] < res.equity_gross[-1]
    )
    check(
        "costs_reduce_net_vs_gross",
        ok,
        f"net_tr={s['total_return']:.6f} gross_tr={s['gross']['total_return']:.6f} "
        f"costs={s['total_costs']:.2f}",
    )


# ── 6. metrics wired through analytics/ (not reimplemented) ────────────────────


def test_metrics_wired_through_analytics():
    bt, fake, dates, _ = _build()
    res = bt.run(dates[0], dates[-1])
    s = res.summary
    eq_net, eq_gross = res.equity_net, res.equity_gross
    ret_net = M.daily_return(eq_net)

    # headline metrics equal direct analytics.metrics calls on the same series
    wired = (
        s["total_return"] == M.total_return(eq_net)
        and s["sharpe"] == M.sharpe(ret_net)
        and s["sortino"] == M.sortino(ret_net)
        and s["max_drawdown"] == M.max_drawdown(eq_net)
        and s["win_rate"] == M.win_rate(res.round_trips)
        and s["gross"]["total_return"] == M.total_return(eq_gross)
    )
    # benchmark block is wired (beta vs SPY is a real float, not None)
    bench_ok = isinstance(s.get("beta"), float)
    check("metrics_wired_through_analytics", wired and bench_ok, f"beta={s.get('beta')}")


# ── 7. risk overlay: spread stop-loss + cointegration re-validation ───────────


def _divergence_history(n: int = 90):
    """AAA flat; BBB = 100 - spread, spread = small sinusoid background + a
    geometric divergence from t=50 that does NOT revert. With zscore_days=30 the
    spread enters the [z_entry, z_stop) band (entry) then climbs past z_stop
    (stop-loss) — the NVDA/AMD-style broken-pair failure mode."""
    dates = _bdays(date(2023, 1, 2), n)
    a = [100.0] * n
    s = [
        float(2.0 * np.sin(t / 2.0) + (0.0 if t < 50 else 1.5 * (1.35 ** (t - 50))))
        for t in range(n)
    ]
    b = [a[t] - s[t] for t in range(n)]
    spy = [400.0 + 0.3 * t for t in range(n)]
    return dates, {
        "AAA": list(zip(dates, a)),
        "BBB": list(zip(dates, b)),
        "SPY": list(zip(dates, spy)),
    }


def _build_divergence():
    dates, history = _divergence_history()
    md = MarketDataService(polygon=_FakePolygon(history), cache=SharedCache())
    s = _settings()
    s.pairs_zscore_days = 30  # wide enough that |z| can reach the 3.5 stop band
    bsig.CANDIDATE_PAIRS = [("AAA", "BBB")]
    bsig._hedge_ratio_and_spread = lambda a, b: (
        1.0,
        np.asarray(a, dtype=float) - np.asarray(b, dtype=float),
    )
    bsig._half_life = lambda spread: 5.0
    bt = PairsBacktester(
        md,
        s,
        cost_model=CostModel(0.0, 0.0, 10.0, 0.0),
        is_cointegrated=lambda a, b, p: True,
        cointegration_pvalue=lambda a, b: 0.01,  # cointegrated → isolate the STOP path
    )
    return bt, dates, s


def test_stop_loss_exit_before_max_hold():
    bt, dates, s = _build_divergence()
    res = bt.run(dates[0], dates[-1])
    ok = len(res.round_trips) == 1
    if ok:
        t = res.round_trips[0]
        ok = t["exit_reason"] == "stop_loss" and t["hold_days"] < s.backtest_max_hold_days
    check("stop_loss_exit_before_max_hold", ok, f"{res.round_trips[:1]}")


def test_cointegration_break_exit():
    # Coint p crosses above threshold while the position is open → coint_break,
    # which preempts the mean-reversion exit the clean data would otherwise give.
    bt, _, dates, _ = _build(cointegration_pvalue=lambda a, b: 0.9)
    res = bt.run(dates[0], dates[-1])
    ok = len(res.round_trips) == 1 and res.round_trips[0]["exit_reason"] == "cointegration_break"
    check("cointegration_break_exit", ok, f"{res.round_trips[:1]}")


def test_entry_skipped_when_z_beyond_stop():
    # Same data: default z_stop=3.5 admits the entry (onset |z|≈3.0); a z_stop of
    # 2.5 means |z| is already beyond the stop at signal time → entry skipped.
    bt_default, _, d1, _ = _build()
    n_default = len(bt_default.run(d1[0], d1[-1]).round_trips)
    bt_lowstop, _, d2, _ = _build(z_stop=2.5)
    n_lowstop = len(bt_lowstop.run(d2[0], d2[-1]).round_trips)
    ok = n_default == 1 and n_lowstop == 0
    check("entry_skipped_when_z_beyond_stop", ok, f"default={n_default} lowstop={n_lowstop}")


def test_missing_coint_p_no_exit():
    # A None coint p must NOT force an exit — the clean pair still leaves via
    # mean_reversion (no spurious cointegration_break on missing data).
    bt, _, dates, _ = _build(cointegration_pvalue=lambda a, b: None)
    res = bt.run(dates[0], dates[-1])
    ok = len(res.round_trips) == 1 and res.round_trips[0]["exit_reason"] == "mean_reversion"
    check("missing_coint_p_no_exit", ok, f"{res.round_trips[:1]}")


# ── 8. disk cache for point-in-time pulls (offline) ───────────────────────────


class _CountingAsof:
    """Provider that counts get_closes_asof calls and returns a fixed series
    (or an empty result when `empty=True`)."""

    def __init__(self, empty: bool = False):
        self.calls = 0
        self.empty = empty

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        self.calls += 1
        return [] if self.empty else [101.0, 101.5, 102.0]

    def get_closes(self, ticker, lookback_days=60):
        self.calls += 1
        return [] if self.empty else [101.0, 101.5, 102.0]


def test_disk_cache_miss_then_hit():
    import tempfile

    from backtest.cache import DiskCachedPriceProvider

    with tempfile.TemporaryDirectory() as d:
        prov = _CountingAsof()
        cached = DiskCachedPriceProvider(prov, cache_dir=d)
        first = cached.get_closes_asof("AAA", "2023-03-15", 60)  # miss → provider + write
        path = os.path.join(d, "AAA", "2023-03-15_60.json")
        wrote_file = os.path.exists(path)
        second = cached.get_closes_asof("AAA", "2023-03-15", 60)  # hit → no provider call
        st = cached.stats()
        ok = (
            first == [101.0, 101.5, 102.0]
            and second == first
            and wrote_file
            and prov.calls == 1  # provider hit exactly once
            and st["hits"] == 1
            and st["misses"] == 1
            and st["files"] == 1
        )
    check("disk_cache_miss_then_hit", ok, f"calls={prov.calls} stats={st}")


def test_disk_cache_distinct_keys():
    import tempfile

    from backtest.cache import DiskCachedPriceProvider

    with tempfile.TemporaryDirectory() as d:
        prov = _CountingAsof()
        cached = DiskCachedPriceProvider(prov, cache_dir=d)
        cached.get_closes_asof("AAA", "2023-03-15", 60)  # miss
        cached.get_closes_asof("AAA", "2023-03-16", 60)  # different date → miss
        cached.get_closes_asof("AAA", "2023-03-15", 30)  # different lookback → miss
        cached.get_closes_asof("AAA", "2023-03-15", 60)  # repeat → hit
        ok = prov.calls == 3 and cached.stats()["files"] == 3
    check("disk_cache_distinct_keys", ok, f"calls={prov.calls}")


def test_no_cache_bypasses_entirely():
    import tempfile

    from backtest.cache import DiskCachedPriceProvider, wrap_if_enabled

    with tempfile.TemporaryDirectory() as d:
        prov = _CountingAsof()
        passthru = wrap_if_enabled(prov, cache_dir=d, enabled=False)
        passthru.get_closes_asof("AAA", "2023-03-15", 60)
        passthru.get_closes_asof("AAA", "2023-03-15", 60)
        # bypass returns the raw provider (not wrapped) and never caches
        is_raw = passthru is prov and not isinstance(passthru, DiskCachedPriceProvider)
        no_files = not os.listdir(d)
        ok = is_raw and prov.calls == 2 and no_files
    check("no_cache_bypasses_entirely", ok, f"calls={prov.calls} is_raw={is_raw}")


def test_disk_cache_empty_short_circuits():
    import json as _json
    import tempfile

    from backtest.cache import DiskCachedPriceProvider

    with tempfile.TemporaryDirectory() as d:
        prov = _CountingAsof(empty=True)
        cached = DiskCachedPriceProvider(prov, cache_dir=d)
        first = cached.get_closes_asof("ZZZ", "2023-03-15", 60)  # miss → empty, sentinel written
        path = os.path.join(d, "ZZZ", "2023-03-15_60.json")
        with open(path) as f:
            on_disk = _json.load(f)  # the sentinel, distinguishable from "not cached"
        second = cached.get_closes_asof("ZZZ", "2023-03-15", 60)  # hit → NO refetch
        ok = (
            first == []
            and second == []
            and on_disk is None  # null sentinel (file exists ⇒ cached; null ⇒ empty)
            and prov.calls == 1  # known-missing is NOT refetched
        )
    check("disk_cache_empty_short_circuits", ok, f"calls={prov.calls} on_disk={on_disk}")


if __name__ == "__main__":
    test_cost_model_math()
    test_business_days()
    test_polygon_get_closes_asof_url_and_slice()
    test_marketdata_asof_date_keyed_cache()
    test_fake_provider_is_point_in_time()
    test_no_lookahead_past_invariant()
    test_known_pair_entry_exit_and_pnl()
    test_costs_reduce_net_vs_gross()
    test_metrics_wired_through_analytics()
    test_stop_loss_exit_before_max_hold()
    test_cointegration_break_exit()
    test_entry_skipped_when_z_beyond_stop()
    test_missing_coint_p_no_exit()
    test_disk_cache_miss_then_hit()
    test_disk_cache_distinct_keys()
    test_no_cache_bypasses_entirely()
    test_disk_cache_empty_short_circuits()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} backtest checks passed")
    sys.exit(0 if passed == len(results) else 1)
