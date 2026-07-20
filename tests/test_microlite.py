"""test_microlite.py -- EXPLORATORY microstructure-lite probe (network-free).

Synthetic daily-OHLCV panel. Covers the overnight/intraday + reversal + Amihud signal math
(incl. zero/missing-volume rejection), the three PRE-DECLARED directions (high-overnight -> LONG,
5-day winner -> SHORT, illiquid -> LONG), z-score + dollar/sector neutrality, aligned beta on
identical rows, the ADV cost model reducing net below gross, the daily-row A/B partition, the
bars-cache guard/purge/resume, and JSON-safety.
"""

import json
import sys
from datetime import date, timedelta

from cashprof.portfolio import cross_sectional_zscore, target_weights
from microlite.engine import MicroLiteBacktester, amihud_scorer, overnight_scorer, reversal_scorer
from microlite.panel import build_ohlcv_panel, coverage_preflight
from microlite.signals import (
    amihud_score,
    intraday_return,
    overnight_return,
    overnight_score,
    reversal_score,
)
from peadmc.costs import ADVCostModel
from surprise.robustness import partition_daily

sys.path.insert(0, ".")
from scripts.run_microlite import run_microlite_study  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _weekdays(a: str, b: str) -> list:
    d, end, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _bar(d, open_, close, vol):
    return {"date": d, "open": open_, "close": close, "adj_close": close, "volume": vol}


def _generic_bars(tickers, dates):
    """Cross-sectionally varied bars (overnight, level and volume vary by column) so quintile
    books form for every signal."""
    bt = {}
    for j, tk in enumerate(tickers):
        rows, prev = [], None
        for i, d in enumerate(dates):
            close = 100.0 + 0.05 * i + j
            open_ = prev * (1.0 + 0.0005 * (j - 5)) if prev is not None else close
            rows.append(_bar(d, open_, close, 1_000_000.0 * (j + 1)))
            prev = close
        bt[tk] = rows
    return bt


TECH = [f"T{i:02d}" for i in range(10)]


# ── signal math ───────────────────────────────────────────────────────────────


def test_signal_math():
    ok = abs(overnight_return(102.0, 100.0) - 0.02) < 1e-12  # open/prev_close - 1
    ok &= abs(intraday_return(101.0, 100.0) - 0.01) < 1e-12  # close/open - 1
    ok &= overnight_return(102.0, 0.0) is None  # non-positive prev close -> None
    ok &= abs(overnight_score([0.01, 0.02, 0.03], min_obs=3) - 0.02) < 1e-12
    ok &= overnight_score([0.01, 0.02], min_obs=3) is None  # too few obs
    # reversal: a WINNER (110 vs 100) -> negative score (short); a LOSER -> positive (long)
    ok &= reversal_score(110.0, 100.0) < 0 and reversal_score(90.0, 100.0) > 0
    # amihud: zero/missing volume rows REJECTED; None if too few valid rows
    ok &= abs(amihud_score([0.02, 0.04], [100.0, 100.0], min_obs=2) - ((0.02 / 100 + 0.04 / 100) / 2)) < 1e-15
    ok &= amihud_score([0.02, 0.04], [0.0, None], min_obs=1) is None  # both volumes rejected
    check("signal_math", ok, "")


# ── pre-declared directions ─────────────────────────────────────────────────────


def test_pre_declared_directions():
    dates = _weekdays("2020-01-01", "2020-03-31")  # ~60 weekdays, > warmup
    sectors = {tk: "Tech" for tk in TECH}

    # OVERNIGHT: T09 high overnight (+), T00 low (-) each day -> T09 LONG, T00 SHORT
    ov = {}
    for j, tk in enumerate(TECH):
        rows, prev = [], None
        for _i, d in enumerate(dates):
            close = 100.0
            open_ = prev * (1.0 + 0.004 * (j - 5)) if prev is not None else close  # overnight ~ 0.4%*(j-5)
            rows.append(_bar(d, open_, close, 1e6))
            prev = close
        ov[tk] = rows
    ov["SPY"] = ov["T00"]  # market column (unused for direction)
    p_ov = build_ohlcv_panel(ov, [*TECH, "SPY"], "SPY")
    t = len(p_ov.dates) - 1
    w = target_weights(cross_sectional_zscore(overnight_scorer()(p_ov, t)), sectors, per_name_cap=0.5)
    ok = w.get("T09", 0) > 0 and w.get("T00", 0) < 0  # LONG high-overnight, SHORT low

    # REVERSAL: T09 a 5-day WINNER (rising) -> SHORT; T00 a LOSER (falling) -> LONG (prices stay > 0)
    rv = {}
    for j, tk in enumerate(TECH):
        rows = []
        for i, d in enumerate(dates):
            close = 100.0 + (j - 5) * 0.05 * i  # gentle; T00 stays ~85, never negative
            rows.append(_bar(d, close, close, 1e6))
        rv[tk] = rows
    rv["SPY"] = rv["T00"]
    p_rv = build_ohlcv_panel(rv, [*TECH, "SPY"], "SPY")
    w2 = target_weights(cross_sectional_zscore(reversal_scorer()(p_rv, len(p_rv.dates) - 1)), sectors, per_name_cap=0.5)
    ok &= w2.get("T09", 0) < 0 and w2.get("T00", 0) > 0  # SHORT winners, LONG losers

    # AMIHUD: T00 tiny volume (illiquid) -> LONG; T09 huge volume (liquid) -> SHORT
    am = {}
    for j, tk in enumerate(TECH):
        rows = []
        for i, d in enumerate(dates):
            close = 100.0 + (0.5 if i % 2 else -0.5)  # nonzero daily returns
            rows.append(_bar(d, close, close, 1_000.0 * (j + 1) ** 3))  # volume rises steeply with j
        am[tk] = rows
    am["SPY"] = am["T09"]
    p_am = build_ohlcv_panel(am, [*TECH, "SPY"], "SPY")
    w3 = target_weights(cross_sectional_zscore(amihud_scorer()(p_am, len(p_am.dates) - 1)), sectors, per_name_cap=0.5)
    ok &= w3.get("T00", 0) > 0 and w3.get("T09", 0) < 0  # LONG illiquid, SHORT liquid
    check("pre_declared_directions", ok, f"ov_T09={w.get('T09')} rev_T09={w2.get('T09')} am_T00={w3.get('T00')}")


# ── engine: aligned beta + ADV costs ────────────────────────────────────────────


def test_engine_adv_cost_and_beta():
    dates = _weekdays("2018-01-01", "2018-12-31")
    panel = build_ohlcv_panel(_generic_bars([*TECH, "SPY"], dates), [*TECH, "SPY"], "SPY")
    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in TECH}, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5).run("2018-01-01")
    ok = len(res.market_return) == len(res.daily_net_return) == len(res.dates)  # aligned rows
    ok &= res.summary["aligned_beta"] is not None
    ok &= len(res.turnover) >= 1 and res.equity_net[-1] < res.equity_gross[-1]  # ADV costs eat net
    check("engine_adv_cost_and_beta", ok, f"net={res.equity_net[-1]:.0f} gross={res.equity_gross[-1]:.0f}")


def test_run_study_json_safe_and_ab():
    dates = _weekdays("2019-01-01", "2022-06-30")  # spans A (<=2020) and B (>=2021)
    panel = build_ohlcv_panel(_generic_bars([*TECH, "SPY"], dates), [*TECH, "SPY"], "SPY")
    payload, conclusion = run_microlite_study(panel, {tk: "Tech" for tk in TECH}, start="2019-01-01", git_commit="x")
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= set(payload["strategies"]) == {"overnight", "reversal", "amihud"}
    for blk in payload["strategies"].values():
        sub = blk["sub_period"]
        ok &= sub["sub_period_A"]["n_days"] > 20 and sub["sub_period_B"]["n_days"] > 20  # daily A/B rows
    ok &= "pairwise_spread_correlations" in payload and "coverage_preflight" in payload
    s = json.dumps(payload)  # JSON-safe native numerics, no default=
    banned = ("GO/NO-GO", "GO-NO-GO", "NO-GO", "PASS", "FAIL", "DSR")
    ok &= isinstance(s, str) and not any(w in conclusion for w in banned)
    check("run_study_json_safe_and_ab", ok, "")


def test_coverage_preflight():
    bars = {"AAA": [_bar("2015-03-02", 10.0, 10.0, 1e6), _bar("2016-03-02", 10.0, 10.0, None)]}
    cov = coverage_preflight(bars)
    ok = cov["2015"]["open_coverage"] == 1.0 and cov["2015"]["volume_coverage"] == 1.0
    ok &= cov["2016"]["volume_coverage"] == 0.0 and cov["2016"]["n_bars"] == 1  # missing volume counted
    check("coverage_preflight", ok, f"2016={cov['2016']}")


def test_bug1_costs_reduce_net_below_gross():
    # A PROFITABLE book that TRADES (turnover > 0) must have net Sharpe < gross Sharpe -- costs
    # can never raise a Sharpe. (Real-path regression: gross/net share a common return base.)
    dates = _weekdays("2018-01-01", "2020-06-30")
    N = 20
    names = [f"P{i:02d}" for i in range(N)]
    tickers = [*names, "SPY"]
    bt = {}
    for j, tk in enumerate(tickers):
        drift = 0.0005 if j < N // 2 else -0.0005  # first half up, second half down
        rows = []
        for i, d in enumerate(dates):
            close = 100.0 * (1.0 + drift) ** i
            rows.append(_bar(d, close, close, 5_000.0 * close))  # LOW dollar volume -> real ADV cost
        bt[tk] = rows
    panel = build_ohlcv_panel(bt, tickers, "SPY")

    def scorer(_p, t):  # LONG the up-drifters (first half) -> profitable gross
        return {tk: (1.0 if i < N // 2 else -1.0) for i, tk in enumerate(names)}

    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in names}, scorer, adv_cost=ADVCostModel(), rebalance_days=5, warmup=5, per_name_cap=0.5).run("2018-01-01")
    s = res.summary
    ok = s["gross_sharpe"] > 0 and len(res.turnover) > 0  # profitable AND trades
    ok &= s["net_sharpe"] < s["gross_sharpe"]  # THE guard: costs must reduce net below gross
    ok &= s["total_fill_cost_usd"] > 0 and s["cost_bps_of_traded"] is not None
    ok &= s["gross_minus_net_daily_return_mean"] >= 0  # daily cost drag is non-negative
    check("bug1_costs_reduce_net_below_gross", ok, f"gross={s['gross_sharpe']:.2f} net={s['net_sharpe']:.2f} cost_bps={s['cost_bps_of_traded']:.1f}")


def test_bug2_dollar_neutral_and_beta_zero_with_missing_prices():
    # Fully market-correlated panel (every name beta = 1.0): a DOLLAR-neutral book cancels the
    # market -> |beta| ~ 0. Inject unpriceable names into a leg -> pre-fix the leg shrank and the
    # book leaked beta; post-fix the priceable-only book stays net$ ~ 0 at EVERY rebalance.
    dates = _weekdays("2018-01-01", "2020-06-30")
    T = len(dates)
    N = 20
    names = [f"M{i:02d}" for i in range(N)]
    tickers = [*names, "SPY"]
    mkt = [0.012 * (((i % 5) - 2) / 2.0) for i in range(T)]  # deterministic market factor
    bt = {}
    for j, tk in enumerate(tickers):
        rows, close = [], 100.0
        for i, d in enumerate(dates):
            idio = 0.0 if tk == "SPY" else 0.006 * (((i + j) % 3) - 1)
            r = mkt[i] + idio  # beta = 1.0 for ALL names
            close = close * (1.0 + r) if i else close
            rows.append(_bar(d, close, close, close * 1e6))
        bt[tk] = rows
    for tk in names[:6]:  # 6 names entirely unpriceable
        for b in bt[tk]:
            b["open"] = b["close"] = b["adj_close"] = None
    panel = build_ohlcv_panel(bt, tickers, "SPY")

    def scorer(_p, t):  # beta-neutral signal (uniform beta anyway); index-parity scores
        return {tk: float((i % 7) - 3) for i, tk in enumerate(names)}

    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in names}, scorer, adv_cost=ADVCostModel(), rebalance_days=5, warmup=5, per_name_cap=0.5).run("2018-01-01")
    ok = len(res.exposures) > 0
    for e in res.exposures:  # net dollar exposure ~ 0 at EVERY rebalance despite the missing prices
        ok &= e["gross_usd"] > 0 and abs(e["net_usd"]) / e["gross_usd"] < 1e-9
    ok &= res.summary["aligned_abs_beta"] is not None and res.summary["aligned_abs_beta"] < 0.10
    check("bug2_dollar_neutral_and_beta_zero_with_missing_prices", ok, f"|beta|={res.summary['aligned_abs_beta']:.3f} max_net_frac={res.summary['max_net_dollar_exposure_frac']}")


def test_bug3_corrupt_price_does_not_explode_equity():
    # Near-zero, stale-then-jump and split-unadjusted prices must be NULLED by the panel bad-data
    # guard (and COUNTED by year), so they can never compound into exploded equity / drawdown.
    import math

    dates = _weekdays("2018-01-01", "2019-12-31")
    T = len(dates)
    N = 30
    names = [f"C{i:02d}" for i in range(N)]
    tickers = [*names, "SPY"]
    bt = {}
    for j, tk in enumerate(tickers):
        rows, c = [], 100.0
        for i, d in enumerate(dates):
            c = c * (1.0 + 0.004 * (((i + j) % 5) - 2)) if i else c  # small varied returns
            rows.append(_bar(d, c, c, 5_000_000.0))
        bt[tk] = rows
    mid = T // 2
    bt[names[0]][mid]["close"] = bt[names[0]][mid]["adj_close"] = 0.002  # near-zero denominator
    bt[names[1]][mid]["close"] = bt[names[1]][mid]["adj_close"] = bt[names[1]][mid]["close"] * 60.0  # supra-floor spike
    bt[names[2]][mid]["close"] = bt[names[2]][mid]["adj_close"] = bt[names[2]][mid]["close"] * 0.3  # split-unadjusted drop
    panel = build_ohlcv_panel(bt, tickers, "SPY")
    cols = [panel.tickers.index(names[k]) for k in (0, 1, 2)]
    ok = all(math.isnan(panel.adj_close[mid, c]) for c in cols)  # all three corruption modes nulled
    ok &= sum(panel.bad_data_by_year.values()) >= 3  # and counted
    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in names}, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5, warmup=25).run("2018-01-01")
    s = res.summary
    ok &= s["total_return_gross"] is not None and abs(s["total_return_gross"]) < 5.0  # plausible, not orders of magnitude
    ok &= s["gross_max_drawdown"] is not None and s["gross_max_drawdown"] < 1.0
    ok &= s["max_drawdown"] is not None and s["max_drawdown"] < 1.0
    check("bug3_corrupt_price_does_not_explode_equity", ok, f"rejections={panel.bad_data_by_year} tr_gross={s['total_return_gross']}")


def test_bug4_low_or_missing_adv_no_runaway_cost():
    # Near-zero-ADV (tiny volume) and missing-volume names must be EXCLUDED so participation
    # (order/ADV$) cannot blow up the sqrt-impact cost; realized cost stays in a sane bps band.
    # Amihud LONGS the illiquid -- exactly the names that produced 1267 bps -- so it is the gate.
    dates = _weekdays("2018-01-01", "2019-12-31")
    N = 30
    names = [f"L{i:02d}" for i in range(N)]
    tickers = [*names, "SPY"]
    bt = {}
    for j, tk in enumerate(tickers):
        rows, c = [], 100.0
        for i, d in enumerate(dates):
            c = c * (1.0 + 0.003 * (((i + j) % 5) - 2)) if i else c
            if tk == "SPY":
                vol = 5_000_000.0
            elif j < 5:
                vol = 20.0  # tiny volume -> ADV$ ~ $2k, far below the $100k floor
            elif j < 8:
                vol = None  # missing volume -> ADV$ None
            else:
                vol = 5_000_000.0
            rows.append(_bar(d, c, c, vol))
        bt[tk] = rows
    panel = build_ohlcv_panel(bt, tickers, "SPY")
    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in names}, amihud_scorer(), adv_cost=ADVCostModel(), rebalance_days=21, warmup=25).run("2018-01-01")
    s = res.summary
    ok = s["cost_bps_of_traded"] is not None and s["cost_bps_of_traded"] < 100.0  # sane band (was 475-1267 bps)
    ok &= s["cost_bps_max"] is not None and s["cost_bps_max"] < 200.0
    check("bug4_low_or_missing_adv_no_runaway_cost", ok, f"cost_bps={s['cost_bps_of_traded']} max={s['cost_bps_max']}")


def test_realistic_sizing_and_beta_stable_across_subperiods():
    # After the fixes a market-neutral book has (a) a realistic $100k sizing (top-25/leg, ~$2k/name)
    # and (b) aligned |beta| of COMPARABLE, small magnitude across sub-periods A and B -- not the
    # 2.33-in-A vs 0.0003-in-B split (that split was corrupt EARLY returns, now guarded).
    dates = _weekdays("2018-01-01", "2023-12-31")
    T = len(dates)
    N = 40
    names = [f"S{i:02d}" for i in range(N)]
    tickers = [*names, "SPY"]
    mkt = [0.01 * (((i % 7) - 3) / 3.0) for i in range(T)]
    bt = {}
    for j, tk in enumerate(tickers):
        rows, c = [], 100.0
        for i, d in enumerate(dates):
            idio = 0.0 if tk == "SPY" else 0.005 * (((i + j) % 3) - 1)
            c = c * (1.0 + mkt[i] + idio) if i else c  # beta = 1.0 for ALL names
            rows.append(_bar(d, c, c, 5_000_000.0))
        bt[tk] = rows
    for k in range(5, 15):  # corrupt EARLY (2018) prices -> pre-guard these caused the A-only beta blowup
        i = k * 7
        bt[names[k]][i]["close"] = bt[names[k]][i]["adj_close"] = 0.003
        bt[names[k]][i + 1]["close"] = bt[names[k]][i + 1]["adj_close"] = bt[names[k]][i + 1]["close"] * 50.0
    panel = build_ohlcv_panel(bt, tickers, "SPY")
    res = MicroLiteBacktester(panel, {tk: "Tech" for tk in names}, overnight_scorer(), adv_cost=ADVCostModel(), rebalance_days=5, warmup=25).run("2018-01-01")
    s = res.summary
    sub = partition_daily(res.dates, res.daily_net_return, res.market_return)
    ba = sub["sub_period_A"]["aligned_abs_beta"]
    bb = sub["sub_period_B"]["aligned_abs_beta"]
    ok = s["names_per_leg_cap"] == 25 and abs(s["target_notional_per_name_usd"] - 2000.0) < 1.0
    ok &= s["max_net_dollar_exposure_frac"] is not None and s["max_net_dollar_exposure_frac"] < 1e-9
    ok &= ba is not None and bb is not None and ba < 0.15 and bb < 0.15  # both small; NO A/B split
    ok &= abs(ba - bb) < 0.15  # comparable magnitude
    check("realistic_sizing_and_beta_stable_across_subperiods", ok, f"|beta| A={ba:.4f} B={bb:.4f} names/leg={s['names_per_leg_cap']}")


def test_barscache_guard_purge_resume():
    import os as _os
    import tempfile as _tf

    from microlite.barscache import GuardedBarsCache, _cache_path, purge_empty_bars
    from surprise.pricecache import QuotaExhausted, QuotaTrackingSession

    session = QuotaTrackingSession()

    class _FakeProvider:
        def __init__(self, session, fail):
            self.session = session
            self.fail = set(fail)
            self.calls = []

        def get_bars_asof(self, ticker, end_date, lookback_days=60):
            self.calls.append(ticker)
            if ticker in self.fail:
                self.session.error_flag = True  # simulate a read/connect timeout / 402
                return []
            return [_bar("2020-01-02", 10.0, 10.0, 1e6)]

    d = _tf.mkdtemp()
    fake = _FakeProvider(session, fail={"ERR"})
    cache = GuardedBarsCache(fake, session, "2020-06-30", 60, cache_dir=d, max_consecutive=3, retries=2, backoff_base=0.0, sleep_fn=lambda s: None)
    ok = bool(cache.fetch("OK")) and _os.path.exists(_cache_path(d, "OK"))  # genuine -> cached
    ok &= cache.fetch("ERR") == [] and not _os.path.exists(_cache_path(d, "ERR"))  # outage -> NOT cached
    ok &= fake.calls.count("ERR") == 2  # retried

    # purge removes bare-empty/null, keeps genuine {"bars": [...]}
    with open(_os.path.join(d, "LEG.json"), "w") as f:
        f.write("[]")
    purged = purge_empty_bars(d)
    ok &= purged == 1 and _os.path.exists(_cache_path(d, "OK"))

    # resume: second run over same dir serves OK from cache, no refetch
    fake2 = _FakeProvider(QuotaTrackingSession(), fail=set())
    cache2 = GuardedBarsCache(fake2, fake2.session, "2020-06-30", 60, cache_dir=d, max_consecutive=3, retries=1, backoff_base=0.0, sleep_fn=lambda s: None)
    ok &= bool(cache2.fetch("OK")) and "OK" not in fake2.calls  # from cache

    # sustained failures -> clean QuotaExhausted
    session3 = QuotaTrackingSession()

    class _AllFail:
        def __init__(self, s):
            self.session = s

        def get_bars_asof(self, t, e, lookback_days=60):
            self.session.error_flag = True
            return []

    cache3 = GuardedBarsCache(_AllFail(session3), session3, "2020-06-30", 60, cache_dir=_tf.mkdtemp(), max_consecutive=2, retries=1, backoff_base=0.0, sleep_fn=lambda s: None)
    raised = False
    try:
        cache3.fetch("A")
        cache3.fetch("B")
    except QuotaExhausted:
        raised = True
    ok &= raised
    check("barscache_guard_purge_resume", ok, f"purged={purged}")


if __name__ == "__main__":
    test_signal_math()
    test_pre_declared_directions()
    test_engine_adv_cost_and_beta()
    test_run_study_json_safe_and_ab()
    test_coverage_preflight()
    test_bug1_costs_reduce_net_below_gross()
    test_bug2_dollar_neutral_and_beta_zero_with_missing_prices()
    test_bug3_corrupt_price_does_not_explode_equity()
    test_bug4_low_or_missing_adv_no_runaway_cost()
    test_realistic_sizing_and_beta_stable_across_subperiods()
    test_barscache_guard_purge_resume()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} microlite checks passed")
    sys.exit(0 if passed == len(results) else 1)
