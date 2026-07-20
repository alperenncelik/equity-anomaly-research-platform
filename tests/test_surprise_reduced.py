"""test_surprise_reduced.py -- EXPLORATORY reduced multi-metric earnings surprise (network-free).

Synthetic earnings/fundamentals/price panel. Covers SUGP seasonal-random-walk arithmetic + the
>=8-quarter requirement; SURGE on a consensus subset; composite with a missing component; the
PRE-DECLARED long-positive/short-negative quintile direction; the daily-row A/B partition; the
gross-vs-net cost effect through the REAL peadmc ADV-cost engine; and JSON-safety.
"""

import json
import sys
from datetime import date, timedelta
from types import SimpleNamespace

from fundpanel.panel import FundamentalsPanel
from surprise.build import build_signed_events, coverage_diagnostic
from surprise.robustness import partition_daily
from surprise.signal import composite, gross_profit_surprise, revenue_surprise

sys.path.insert(0, ".")
from scripts.run_surprise_reduced import run_surprise_study  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _biz_days(a: str, b: str) -> list:
    d, end, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class _FakePrices:
    """{ticker: {date: close}}; get_closes_asof returns closes dated <= end (last `lookback`)."""

    def __init__(self, history):
        self.history = history

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date)[:10])
        series = self.history.get(ticker, {})
        closes = [px for dt, px in sorted(series.items()) if dt <= end]
        return [float(x) for x in closes[-lookback_days:]]


def _gp_rows(qends, gp_values, ta=1000.0):
    return [
        {
            "period_end_date": pe,
            "filing_date": (date.fromisoformat(pe) + timedelta(days=46)).isoformat(),
            "gross_profit": gp,
            "total_assets": ta,
        }
        for pe, gp in zip(qends, gp_values)
    ]


# ── tests ─────────────────────────────────────────────────────────────────────


def test_sugp_srwd_arithmetic_and_min_quarters():
    # priors flat-then-linear: 8 priors [100]*4 + [140,150,160,170] with q=200.
    prior = [100.0, 100.0, 100.0, 100.0, 140.0, 150.0, 160.0, 170.0]
    # seasonal diffs: prior[4..7]-prior[0..3] = 40,50,60,70 -> drift 55; E = prior[-4](140)+55 = 195
    gp = [*prior, 200.0]  # 8 priors + q
    sugp = gross_profit_surprise(gp, 1000.0)
    ok = abs(sugp - (200.0 - 195.0) / 1000.0) < 1e-12  # (200-195)/1000 = 0.005
    # < 8 priors -> None
    ok &= gross_profit_surprise([100.0] * 7 + [200.0], 1000.0) is None
    # a required recent prior missing -> None (never zero-filled)
    ok &= gross_profit_surprise([*prior[:-1], None, 200.0], 1000.0) is None
    # non-positive size -> None
    ok &= gross_profit_surprise(gp, 0.0) is None
    check("sugp_srwd_arithmetic_and_min_quarters", ok, f"sugp={sugp}")


def test_surge_and_composite_missing_component():
    ok = abs(revenue_surprise(1100.0, 1000.0, 1000.0) - 0.1) < 1e-12
    ok &= revenue_surprise(1100.0, None, 1000.0) is None  # no consensus -> None
    ok &= abs(composite(0.5, None) - 0.5) < 1e-12  # SUGP-only (SURGE missing) -> SUGP
    ok &= abs(composite(0.4, 0.6) - 0.5) < 1e-12  # both present -> average
    ok &= composite(None, None) is None
    check("surge_and_composite_missing_component", ok, "")


def test_pre_declared_direction_quintile():
    # 10 names, SUGP increasing with i (flat priors, q = 100 + 10*i).
    qends = ["2013-03-31", "2013-06-30", "2013-09-30", "2013-12-31", "2014-03-31",
             "2014-06-30", "2014-09-30", "2014-12-31", "2015-03-31"]
    rows = {f"T{i:02d}": _gp_rows(qends, [100.0] * 8 + [100.0 + 10.0 * i]) for i in range(10)}
    fp = FundamentalsPanel(rows, lag_days=90)
    events = [SimpleNamespace(ticker=f"T{i:02d}", report_date=date(2015, 6, 1), before_market=True, surprise=float(i)) for i in range(10)]
    comp_events, eps_events, presence = build_signed_events(events, fp)
    dir_of = {e.ticker: e.surprise for e in comp_events}
    # LOW growth-surprise (T00/T01) SHORT (-1); HIGH (T08/T09) LONG (+1)
    ok = dir_of.get("T09") == 1.0 and dir_of.get("T08") == 1.0
    ok &= dir_of.get("T00") == -1.0 and dir_of.get("T01") == -1.0
    ok &= presence["sugp_present_frac"] == 1.0 and presence["n_long"] == 2 and presence["n_short"] == 2
    check("pre_declared_direction_quintile", ok, f"T09={dir_of.get('T09')} T00={dir_of.get('T00')}")


def test_coverage_and_surge_presence():
    qends = ["2013-03-31", "2013-06-30", "2013-09-30", "2013-12-31", "2014-03-31",
             "2014-06-30", "2014-09-30", "2014-12-31", "2015-03-31"]
    fp = FundamentalsPanel({"AAA": _gp_rows(qends, [100.0] * 8 + [150.0])}, lag_days=90)
    raw = {"AAA": [
        {"ticker": "AAA", "report_date": "2015-06-01", "actual_eps": 1.0, "consensus_eps": 0.8,
         "revenue_actual": None, "revenue_estimate": None},  # EODHD reality: no revenue consensus
    ]}
    cov = coverage_diagnostic(raw, fp)
    ok = cov["n_events"] == 1 and cov["eps_actual_and_consensus_frac"] == 1.0
    ok &= cov["revenue_actual_and_consensus_frac"] == 0.0  # SURGE not implementable
    ok &= cov["gross_profit_surprise_computable_frac"] == 1.0
    # SURGE present only where a consensus is supplied
    ev = [SimpleNamespace(ticker="AAA", report_date=date(2015, 6, 1), before_market=True, surprise=0.2)]
    _, _, pres = build_signed_events(ev, fp, revenue_of={("AAA", "2015-06-01"): (1200.0, 1000.0)})
    ok &= pres["surge_present_frac"] == 1.0
    check("coverage_and_surge_presence", ok, f"cov={cov['revenue_actual_and_consensus_frac']}")


def test_daily_partition_ab_2022():
    dates = [d.isoformat() for d in _biz_days("2019-01-01", "2022-12-31")]
    net = [0.001 if d <= "2020-12-31" else -0.0005 for d in dates]  # alive A, dead B
    mkt = [0.0 for _ in dates]
    sub = partition_daily(dates, net, mkt)
    ok = sub["sub_period_A"]["net_sharpe"] > 0 and sub["sub_period_B"]["net_sharpe"] < 0
    ok &= sub["sub_period_A"]["n_days"] > 100 and sub["regime_2022"]["n_days"] > 100
    ok &= all(d <= "2020-12-31" for d in dates[: sub["sub_period_A"]["n_days"]])
    check("daily_partition_ab_2022", ok, f"A={sub['sub_period_A']['net_sharpe']:.2f} B={sub['sub_period_B']['net_sharpe']:.2f}")


def test_run_study_gross_vs_net_and_json_safe():
    days = _biz_days("2018-01-01", "2018-12-31")
    # rising prices for two names + SPY, full daily grid
    hist = {tk: {d: 100.0 + 0.1 * i for i, d in enumerate(days)} for tk in ("HI", "LO", "SPY")}
    md = _FakePrices(hist)
    qends = ["2015-09-30", "2015-12-31", "2016-03-31", "2016-06-30", "2016-09-30",
             "2016-12-31", "2017-03-31", "2017-06-30", "2017-09-30"]
    fp = FundamentalsPanel({
        "HI": _gp_rows(qends, [100.0] * 8 + [200.0]),  # big positive GP surprise -> long
        "LO": _gp_rows(qends, [100.0] * 8 + [50.0]),   # negative -> short
    }, lag_days=90)
    events = [
        SimpleNamespace(ticker="HI", report_date=date(2018, 2, 1), before_market=True, surprise=0.3),
        SimpleNamespace(ticker="LO", report_date=date(2018, 2, 1), before_market=True, surprise=-0.3),
    ]
    adv_of = {("HI", "2018-02-01"): 1e9, ("LO", "2018-02-01"): 1e9}  # large ADV: cap never binds
    tier_of = {("HI", "2018-02-01"): 1, ("LO", "2018-02-01"): 1}
    payload, conclusion = run_surprise_study(
        events, fp, md, adv_of, tier_of, start="2018-01-01", end="2018-12-31",
        raw_rows_by_ticker={"HI": [{"ticker": "HI", "report_date": "2018-02-01", "actual_eps": 1.0, "consensus_eps": 0.8}]},
        git_commit="x",
    )
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= set(payload["strategies"]) == {"composite", "eps_pead"}
    ok &= "cost_sensitivity" in payload and "sub_period_robustness" in payload
    ok &= payload["cost_sensitivity"]["total_costs"] > 0.0  # ADV costs were charged (trades happened)
    s = json.dumps(payload)  # JSON-safe, native numerics, no default=
    banned = ("GO/NO-GO", "GO-NO-GO", "NO-GO", "PASS", "FAIL", "DSR")
    ok &= isinstance(s, str) and not any(w in conclusion for w in banned)
    check("run_study_gross_vs_net_and_json_safe", ok, f"costs={payload['cost_sensitivity']['total_costs']:.2f}")


def test_adv_cache_poison_guard():
    import json as _json
    import os as _os
    import tempfile as _tf

    from scripts.run_surprise_reduced import _build_adv_map

    class _Bars:
        """get_bars_asof: raises for ERR (402/quota), returns [] for EMPTY, good bars for OK."""

        def get_bars_asof(self, ticker, end_date, lookback_days=60):
            if ticker == "ERR":
                raise ConnectionError("HTTP 402 daily limit")
            if ticker == "EMPTY":
                return []
            return [{"close": 10.0, "volume": 1000.0} for _ in range(lookback_days)]

    def _ev(tk):
        return SimpleNamespace(ticker=tk, report_date=date(2020, 3, 2), before_market=True, surprise=0.0)

    d = _tf.mkdtemp()
    path = _os.path.join(d, "adv.json")
    events = [_ev("OK"), _ev("ERR"), _ev("EMPTY")]
    adv_of = _build_adv_map(_Bars(), events, 21, cache_path=path)

    # genuine name cached + returned; error/empty names NOT cached and NOT in adv_of
    ok = ("OK", "2020-03-02") in adv_of and adv_of[("OK", "2020-03-02")] > 0.0
    ok &= ("ERR", "2020-03-02") not in adv_of and ("EMPTY", "2020-03-02") not in adv_of
    cache = _json.load(open(path))
    ok &= "OK|2020-03-02" in cache and "ERR|2020-03-02" not in cache and "EMPTY|2020-03-02" not in cache

    # a pre-existing VALID cache entry survives an errored run (not overwritten/removed)
    with open(path, "w") as f:
        _json.dump({"PRE|2020-03-02": 123.0}, f)
    adv2 = _build_adv_map(_Bars(), [_ev("PRE"), _ev("ERR")], 21, cache_path=path)
    ok &= adv2[("PRE", "2020-03-02")] == 123.0 and ("ERR", "2020-03-02") not in adv2
    ok &= _json.load(open(path)).get("PRE|2020-03-02") == 123.0
    check("adv_cache_poison_guard", ok, f"adv_of={adv_of}")


def test_pricecache_durable_no_poison_and_resume():
    import os as _os
    import tempfile as _tf

    from backtest.cache import DiskCachedPriceProvider
    from surprise.pricecache import QuotaExhausted, QuotaGuard, QuotaTrackingSession, RaiseOn402

    session = QuotaTrackingSession()

    class _Fake:
        """Genuine data for names in `ok`; a simulated 402 (session flag + []) for the rest."""

        price_asof_tag = "eodhd_test"

        def __init__(self, session, ok):
            self.session = session
            self.ok = set(ok)
            self.fetches = []

        def get_closes_asof(self, t, d, lookback_days=60):
            self.fetches.append(t)
            if t not in self.ok:
                self.session.quota_flag = True  # simulate EODHD 402 (returns [], no raise)
                return []
            return [100.0]

    d = _tf.mkdtemp()
    fake = _Fake(session, ok={"A", "B"})
    md = QuotaGuard(DiskCachedPriceProvider(RaiseOn402(fake, session), cache_dir=d), max_consecutive=2)

    ok = md.get_closes_asof("A", "2020-01-02", 5) == [100.0]  # genuine -> cached
    ok &= md.get_closes_asof("B", "2020-01-02", 5) == [100.0]
    # C -> 402: RaiseOn402 raises -> DiskCached stores NOTHING -> QuotaGuard consecutive=1 -> []
    ok &= md.get_closes_asof("C", "2020-01-02", 5) == []
    ok &= not _os.path.exists(_os.path.join(d, "C", "2020-01-02_5.json"))  # NO poison entry
    # D -> 402: consecutive=2 >= max -> clean QuotaExhausted stop
    raised = False
    try:
        md.get_closes_asof("D", "2020-01-02", 5)
    except QuotaExhausted:
        raised = True
    ok &= raised
    # genuine entries are DURABLE on disk (survive to the next day)
    ok &= _os.path.exists(_os.path.join(d, "A", "2020-01-02_5.json"))
    ok &= _os.path.exists(_os.path.join(d, "B", "2020-01-02_5.json"))

    # SECOND run (quota reset -> all names ok), SAME cache dir: A served from cache (no refetch),
    # C now genuinely fetched -> resume completes.
    session2 = QuotaTrackingSession()
    fake2 = _Fake(session2, ok={"A", "B", "C", "D"})
    md2 = QuotaGuard(DiskCachedPriceProvider(RaiseOn402(fake2, session2), cache_dir=d), max_consecutive=2)
    ok &= md2.get_closes_asof("A", "2020-01-02", 5) == [100.0] and "A" not in fake2.fetches
    ok &= md2.get_closes_asof("C", "2020-01-02", 5) == [100.0] and "C" in fake2.fetches
    check("pricecache_durable_no_poison_and_resume", ok, f"fetches2={fake2.fetches}")


def test_build_adv_map_quota_propagates_and_resumes():
    import json as _json
    import os as _os
    import tempfile as _tf

    from scripts.run_surprise_reduced import _build_adv_map
    from surprise.pricecache import QuotaExhausted

    class _Md:
        def __init__(self, exhaust_after):
            self.calls = 0
            self.n = exhaust_after

        def get_bars_asof(self, t, d, lookback_days=60):
            self.calls += 1
            if self.calls > self.n:
                raise QuotaExhausted("sustained quota")
            return [{"close": 10.0, "volume": 1000.0} for _ in range(lookback_days)]

    def _ev(tk):
        return SimpleNamespace(ticker=tk, report_date=date(2020, 3, 2), before_market=True, surprise=0.0)

    d = _tf.mkdtemp()
    path = _os.path.join(d, "adv.json")
    events = [_ev(f"E{i}") for i in range(5)]

    # day 1: E0,E1 genuine then QuotaExhausted -> propagates, genuine persisted in finally
    raised = False
    try:
        _build_adv_map(_Md(exhaust_after=2), events, 21, cache_path=path)
    except QuotaExhausted:
        raised = True
    ok = raised
    cache = _json.load(open(path))
    ok &= len(cache) == 2 and "E0|2020-03-02" in cache and "E2|2020-03-02" not in cache

    # day 2: quota reset -> resume from cache, fetch only the missing E2..E4 -> complete
    md2 = _Md(exhaust_after=100)
    adv2 = _build_adv_map(md2, events, 21, cache_path=path)
    ok &= len(adv2) == 5 and md2.calls == 3  # E0,E1 from cache; only E2,E3,E4 fetched
    check("build_adv_map_quota_propagates_and_resumes", ok, f"calls2={md2.calls}")


def test_fundcache_outage_guard_and_purge():
    import json as _json
    import os as _os
    import tempfile as _tf

    from surprise.fundcache import (
        GuardedFundamentalsCache,
        _cache_path,
        purge_empty_entries,
    )
    from surprise.pricecache import QuotaTrackingSession

    session = QuotaTrackingSession()

    class _FakeFundClient:
        """get_fundamentals_history returns [] for outage names (session error flag), genuine
        [] for a valid 200-empty, else genuine rows -- mirroring EODHD's swallow-to-[]."""

        def __init__(self, session, fail, empty):
            self.session = session
            self.fail = set(fail)
            self.empty = set(empty)
            self.calls = []

        def get_fundamentals_history(self, ticker):
            self.calls.append(ticker)
            if ticker in self.fail:
                self.session.error_flag = True  # simulate a read/connect timeout / non-200
                return []
            if ticker in self.empty:
                return []  # genuine 200-empty (no flag)
            return [{"period_end_date": "2020-03-31", "gross_profit": 100.0, "total_assets": 1000.0}]

    d = _tf.mkdtemp()
    fake = _FakeFundClient(session, fail={"BP"}, empty={"EMP"})
    cache = GuardedFundamentalsCache(
        fake, session, cache_dir=d, max_consecutive=3, retries=2, backoff_base=0.0, sleep_fn=lambda s: None
    )

    ok = bool(cache.fetch("AAA")) and _os.path.exists(_cache_path(d, "AAA"))  # genuine -> cached
    # a genuine 200-empty IS cached, EXPLICITLY as {"rows": []} (distinct from bare-empty poison)
    ok &= cache.fetch("EMP") == [] and _json.load(open(_cache_path(d, "EMP"))) == {"rows": []}
    # OUTAGE name: retried (retries=2) then [] UNCACHED (no poison) -> retries next run
    ok &= cache.fetch("BP") == [] and not _os.path.exists(_cache_path(d, "BP"))
    ok &= fake.calls.count("BP") == 2
    before = len(fake.calls)
    cache.fetch("AAA")  # cache hit -> no client call
    ok &= len(fake.calls) == before

    # PURGE: legacy bare-empty / null / zero-length are removed; genuine {"rows":[]} + legacy
    # non-empty are KEPT.
    with open(_os.path.join(d, "LEG_EMPTY.json"), "w") as f:
        f.write("[]")
    with open(_os.path.join(d, "LEG_NULL.json"), "w") as f:
        f.write("null")
    with open(_os.path.join(d, "ZERO.json"), "w") as f:
        f.write("")
    with open(_os.path.join(d, "LEG_DATA.json"), "w") as f:
        f.write('[{"gross_profit": 1.0}]')
    purged = purge_empty_entries(d)
    ok &= purged == 3
    ok &= not _os.path.exists(_os.path.join(d, "LEG_EMPTY.json"))
    ok &= _os.path.exists(_os.path.join(d, "LEG_DATA.json"))  # legacy non-empty kept
    ok &= _os.path.exists(_cache_path(d, "EMP"))  # genuine {"rows": []} NOT purged
    ok &= _os.path.exists(_cache_path(d, "AAA"))  # genuine data NOT purged
    check("fundcache_outage_guard_and_purge", ok, f"purged={purged} bp_calls={fake.calls.count('BP')}")


def test_fundcache_sustained_failure_clean_exit():
    import tempfile as _tf

    from surprise.fundcache import GuardedFundamentalsCache, build_fundamentals_panel
    from surprise.pricecache import QuotaExhausted, QuotaTrackingSession

    session = QuotaTrackingSession()

    class _AllFail:
        def __init__(self, session):
            self.session = session

        def get_fundamentals_history(self, ticker):
            self.session.error_flag = True  # sustained outage: every name times out
            return []

    d = _tf.mkdtemp()
    cache = GuardedFundamentalsCache(
        _AllFail(session), session, cache_dir=d, max_consecutive=3, retries=1, backoff_base=0.0, sleep_fn=lambda s: None
    )
    raised = False
    try:
        build_fundamentals_panel([f"N{i}" for i in range(10)], cache, lag_days=90)
    except QuotaExhausted:
        raised = True
    ok = raised and cache.count_files() == 0  # clean exit, nothing cached (no poison)
    check("fundcache_sustained_failure_clean_exit", ok, f"consecutive={cache.consecutive_failures}")


if __name__ == "__main__":
    test_sugp_srwd_arithmetic_and_min_quarters()
    test_surge_and_composite_missing_component()
    test_pre_declared_direction_quintile()
    test_coverage_and_surge_presence()
    test_daily_partition_ab_2022()
    test_run_study_gross_vs_net_and_json_safe()
    test_adv_cache_poison_guard()
    test_pricecache_durable_no_poison_and_resume()
    test_build_adv_map_quota_propagates_and_resumes()
    test_fundcache_outage_guard_and_purge()
    test_fundcache_sustained_failure_clean_exit()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} surprise-reduced checks passed")
    sys.exit(0 if passed == len(results) else 1)
