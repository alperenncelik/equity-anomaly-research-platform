"""test_peadbt.py — OFFLINE event-driven PEAD backtest tests, network-free with a
SYNTHETIC in-memory price history + hand-built earnings events.

Covers the invariants that make a PEAD proof-of-edge trustworthy:
  (a) surprise math + honesty gates MIRROR strategies.pead_strategy._eps_surprise
      EXACTLY (parity across beats/misses/placeholder/artifact/missing);
  (b) entry timing (no look-ahead): BeforeMarket → report-date close; AfterMarket /
      unknown → the NEXT trading day's close; report beyond range → un-enterable;
  (c) NO LOOK-AHEAD: extending the future (later --end, different future prices)
      never changes a past day's equity or a trade that already closed;
  (d) a known synthetic drift produces the expected SIGNED P&L (long profits on an
      up-drift after a beat; short profits on a down-drift after a miss), and costs
      reduce net vs gross;
  (e) the fixed holding horizon exits at the close after N trading days (max_hold),
      and a position still open on the final day is flushed (end_of_backtest).

The price math is fully controlled by the fake; the surprise/gating/timing/engine
logic under test is the real peadbt code. No network anywhere.
"""

from __future__ import annotations

from datetime import date

from backtest.costs import CostModel
from backtest.engine import business_days
from config.settings import Settings
from peadbt.engine import PEADBacktester
from peadbt.events import EarningsEvent, build_events, entry_index
from strategies.pead_strategy import _eps_surprise

MAX_ABS = 1.0

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── fakes / fixtures ──────────────────────────────────────────────────────────


class _FakePrices:
    """Point-in-time price provider over an in-memory {ticker: {date: close}}.
    get_closes_asof returns ONLY closes dated on/before end_date (no look-ahead by
    construction) and records every (ticker, end_date) it is asked for."""

    def __init__(self, history: dict[str, dict[date, float]]) -> None:
        self.history = {t: dict(sorted(v.items())) for t, v in history.items()}
        self.asof_calls: list[tuple[str, date]] = []

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
        self.asof_calls.append((ticker, end))
        series = self.history.get(ticker, {})
        closes = [px for dt, px in series.items() if dt <= end]
        return [float(x) for x in closes[-lookback_days:]]


def _settings(hold_days: int = 2, threshold: float = 0.0) -> Settings:
    s = Settings()
    s.backtest_initial_capital = 100_000.0
    s.backtest_position_notional_pct = 0.10
    s.backtest_slippage_bps = 5.0
    s.backtest_commission_bps = 0.0
    s.backtest_commission_per_share = 0.0
    s.backtest_min_commission = 0.0
    s.pead_surprise_threshold = threshold
    s.pead_max_hold_days = hold_days
    s.pead_max_abs_surprise = MAX_ABS
    return s


def _flat_spy(dates: list[date]) -> dict[date, float]:
    return {d: 400.0 for d in dates}


# ── (a) surprise + honesty-gate parity with the live strategy ─────────────────


def test_surprise_and_gates_mirror_strategy():
    cases = [
        (1.10, 1.00),  # beat
        (0.90, 1.00),  # miss
        (1.00, 1.00),  # exact-zero (usable, no signal)
        (0.00, 1.00),  # actual==0 placeholder → None → excluded
        (1.00, 0.00),  # consensus 0 → None → excluded
        (5.00, 1.00),  # |surprise|>max_abs → None → excluded
        (None, 1.00),  # not reported → excluded
        (1.00, None),  # no estimate → excluded
    ]
    rows = {
        "AAA": [
            {
                "ticker": "AAA",
                "report_date": "2023-03-01",
                "timing": "AfterMarket",
                "actual_eps": a,
                "consensus_eps": c,
            }
            for a, c in cases
        ]
    }
    events = build_events(rows, MAX_ABS, "2022-01-01", "2026-06-30")
    # exactly the cases where _eps_surprise is non-None survive, with the SAME value.
    expected = [(_eps_surprise(a, c, MAX_ABS)) for a, c in cases]
    kept = [e.surprise for e in events]
    surviving = [x for x in expected if x is not None]
    check(
        "parity: surviving count",
        len(kept) == len(surviving),
        f"kept {len(kept)} vs strategy {len(surviving)}",
    )
    check("parity: surprise values", sorted(kept) == sorted(surviving), f"{kept} vs {surviving}")


def test_out_of_range_and_bad_date_excluded():
    rows = {
        "AAA": [
            {
                "ticker": "AAA",
                "report_date": "2019-01-01",
                "timing": "AfterMarket",
                "actual_eps": 1.1,
                "consensus_eps": 1.0,
            },  # before range
            {
                "ticker": "AAA",
                "report_date": "not-a-date",
                "timing": "AfterMarket",
                "actual_eps": 1.1,
                "consensus_eps": 1.0,
            },  # unparseable
            {
                "ticker": "AAA",
                "report_date": "2023-05-01",
                "timing": "AfterMarket",
                "actual_eps": 1.1,
                "consensus_eps": 1.0,
            },  # in range → kept
        ]
    }
    events = build_events(rows, MAX_ABS, "2022-01-01", "2024-12-31")
    check("range/date gate keeps 1", len(events) == 1, f"{len(events)}")
    check("kept the in-range event", events[0].report_date == date(2023, 5, 1))


# ── (b) entry timing (no look-ahead) ──────────────────────────────────────────


def test_entry_timing_mapping():
    dates = business_days("2023-01-02", "2023-01-13")  # Mon..Fri x2 weeks
    # 2023-01-04 is a Wednesday (a business day in the list).
    bmo = entry_index(date(2023, 1, 4), before_market=True, dates=dates)
    amc = entry_index(date(2023, 1, 4), before_market=False, dates=dates)
    check("BMO → same-day close", dates[bmo] == date(2023, 1, 4), f"{dates[bmo]}")
    check("AMC → next-day close", dates[amc] == date(2023, 1, 5), f"{dates[amc]}")

    # BeforeMarket on a Saturday → first business day on/after = Monday 01-09.
    wknd = entry_index(date(2023, 1, 7), before_market=True, dates=dates)
    check("weekend BMO rolls to next b-day", dates[wknd] == date(2023, 1, 9), f"{dates[wknd]}")

    # A report on/after the last date is un-enterable.
    beyond = entry_index(date(2023, 1, 20), before_market=False, dates=dates)
    check("report beyond range → None", beyond is None, f"{beyond}")


# ── (d) known synthetic drift → expected signed P&L ───────────────────────────


def _run_single(surprise_event: EarningsEvent, prices: dict[date, float], start, end, hold=2):
    dates = business_days(start, end)
    md = _FakePrices({surprise_event.ticker: prices, "SPY": _flat_spy(dates)})
    bt = PEADBacktester(
        market_data=md,
        settings=_settings(hold_days=hold),
        events=[surprise_event],
        cost_model=CostModel(0.0, 0.0, 5.0, 0.0),
        hold_days=hold,
        universe_size=1,
    )
    return bt.run(start, end), md


def test_long_profits_on_updrift_costs_reduce_net():
    # AMC beat on 01-03 → entry at 01-04 close (100). Drift up; hold 2 days → exit 01-06 (110).
    ev = EarningsEvent(
        "AAA",
        date(2023, 1, 3),
        before_market=False,
        timing_known=True,
        actual_eps=1.10,
        consensus_eps=1.00,
        surprise=0.10,
    )
    prices = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 105.0,
        date(2023, 1, 6): 110.0,
        date(2023, 1, 9): 110.0,
        date(2023, 1, 10): 110.0,
    }
    res, _ = _run_single(ev, prices, "2023-01-02", "2023-01-10", hold=2)
    check("one round-trip", len(res.round_trips) == 1, f"{len(res.round_trips)}")
    rt = res.round_trips[0]
    check("side long", rt["side"] == "long")
    check("exit reason max_hold (not last day)", rt["exit_reason"] == "max_hold", rt["exit_reason"])
    check("hold_days == 2", rt["hold_days"] == 2, str(rt["hold_days"]))
    # q = (0.10*100000)/100 = 100 shares; gross = 100*(110-100) = 1000.
    check("gross pnl ~1000", abs(rt["gross_pnl"] - 1000.0) < 1e-6, str(rt["gross_pnl"]))
    check("cost > 0", rt["cost"] > 0, str(rt["cost"]))
    check("net < gross", rt["pnl"] < rt["gross_pnl"], f"{rt['pnl']} vs {rt['gross_pnl']}")
    # entry cost 10000*5bps=5; exit 11000*5bps=5.5; net = 1000-10.5 = 989.5
    check("net pnl ~989.5", abs(rt["pnl"] - 989.5) < 1e-6, str(rt["pnl"]))
    check("final net equity", abs(res.equity_net[-1] - 100989.5) < 1e-6, str(res.equity_net[-1]))


def test_short_profits_on_downdrift():
    ev = EarningsEvent(
        "BBB",
        date(2023, 1, 3),
        before_market=False,
        timing_known=True,
        actual_eps=0.90,
        consensus_eps=1.00,
        surprise=-0.10,
    )
    prices = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 95.0,
        date(2023, 1, 6): 90.0,
        date(2023, 1, 9): 90.0,
        date(2023, 1, 10): 90.0,
    }
    res, _ = _run_single(ev, prices, "2023-01-02", "2023-01-10", hold=2)
    rt = res.round_trips[0]
    check("side short", rt["side"] == "short")
    # short: direction -1, gross = -1*100*(90-100) = +1000
    check("short gross pnl ~1000", abs(rt["gross_pnl"] - 1000.0) < 1e-6, str(rt["gross_pnl"]))
    check("short net < gross", rt["pnl"] < rt["gross_pnl"])


def test_gross_exposure_cap_sizes_down_and_skips():
    # Three AMC beats all reporting 01-03 → all enter at 01-04 close (=100), flat after.
    # capital 100k, notional_pct 0.10 → each FULL leg = $10k; cap gross at 0.15× = $15k.
    #   AAA opens full ($10k) → book gross 10k;
    #   BBB sized to remaining headroom ($5k) → book gross exactly at the $15k cap;
    #   CCC has no headroom left → SKIPPED (counted, not fabricated).
    def ev(tk):
        return EarningsEvent(
            tk,
            date(2023, 1, 3),
            before_market=False,
            timing_known=True,
            actual_eps=1.10,
            consensus_eps=1.00,
            surprise=0.10,
        )

    flat = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 100.0,
        date(2023, 1, 6): 100.0,
        date(2023, 1, 9): 100.0,
        date(2023, 1, 10): 100.0,
    }
    start, end = "2023-01-02", "2023-01-10"
    dates = business_days(start, end)
    md = _FakePrices({"AAA": flat, "BBB": flat, "CCC": flat, "SPY": _flat_spy(dates)})
    bt = PEADBacktester(
        market_data=md,
        settings=_settings(hold_days=2),
        events=[ev("AAA"), ev("BBB"), ev("CCC")],
        cost_model=CostModel(0.0, 0.0, 0.0, 0.0),
        hold_days=2,
        max_gross_exposure=0.15,
        universe_size=3,
    )
    res = bt.run(start, end)
    trips = {t["ticker"]: t for t in res.round_trips}
    check(
        "AAA full notional 10k",
        abs(trips["AAA"]["entry_notional"] - 10_000.0) < 1e-6,
        str(trips.get("AAA", {}).get("entry_notional")),
    )
    check(
        "BBB sized to headroom 5k",
        abs(trips["BBB"]["entry_notional"] - 5_000.0) < 1e-6,
        str(trips.get("BBB", {}).get("entry_notional")),
    )
    check("CCC skipped (no headroom)", "CCC" not in trips, str(list(trips)))
    check(
        "one gross-cap skip",
        res.summary["skipped"]["gross_cap_full"] == 1,
        str(res.summary["skipped"]["gross_cap_full"]),
    )
    tot = trips["AAA"]["entry_notional"] + trips["BBB"]["entry_notional"]
    check("book gross == cap 15k", abs(tot - 15_000.0) < 1e-6, str(tot))


def test_uncapped_default_opens_full_notional():
    # Same two simultaneous events but NO cap → both open at full $10k (regression:
    # default behavior unchanged; entry_notional == notional_pct × capital).
    def ev(tk):
        return EarningsEvent(
            tk,
            date(2023, 1, 3),
            before_market=False,
            timing_known=True,
            actual_eps=1.10,
            consensus_eps=1.00,
            surprise=0.10,
        )

    flat = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 100.0,
        date(2023, 1, 6): 100.0,
        date(2023, 1, 9): 100.0,
        date(2023, 1, 10): 100.0,
    }
    start, end = "2023-01-02", "2023-01-10"
    dates = business_days(start, end)
    md = _FakePrices({"AAA": flat, "BBB": flat, "SPY": _flat_spy(dates)})
    bt = PEADBacktester(
        market_data=md,
        settings=_settings(hold_days=2),
        events=[ev("AAA"), ev("BBB")],
        cost_model=CostModel(0.0, 0.0, 0.0, 0.0),
        hold_days=2,
        universe_size=2,
    )
    res = bt.run(start, end)
    check("both legs opened", len(res.round_trips) == 2, str(len(res.round_trips)))
    for t in res.round_trips:
        check(
            f"{t['ticker']} full 10k",
            abs(t["entry_notional"] - 10_000.0) < 1e-6,
            str(t["entry_notional"]),
        )
    check(
        "no gross-cap skips",
        res.summary["skipped"]["gross_cap_full"] == 0,
        str(res.summary["skipped"]["gross_cap_full"]),
    )


# ── (e) end-of-backtest flush ─────────────────────────────────────────────────


def test_open_position_flushed_on_last_day():
    # hold=10 but the window ends before the horizon → forced end_of_backtest flush.
    ev = EarningsEvent(
        "AAA",
        date(2023, 1, 3),
        before_market=False,
        timing_known=True,
        actual_eps=1.10,
        consensus_eps=1.00,
        surprise=0.10,
    )
    prices = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 103.0,
        date(2023, 1, 6): 107.0,
    }
    res, _ = _run_single(ev, prices, "2023-01-02", "2023-01-06", hold=10)
    check("flushed exactly one trip", len(res.round_trips) == 1, str(len(res.round_trips)))
    rt = res.round_trips[0]
    check("reason end_of_backtest", rt["exit_reason"] == "end_of_backtest", rt["exit_reason"])
    check("exit at last close 107", abs(rt["exit_price"] - 107.0) < 1e-9, str(rt["exit_price"]))


# ── (c) NO LOOK-AHEAD invariant ───────────────────────────────────────────────


def test_no_lookahead_future_prices_dont_change_the_past():
    ev = EarningsEvent(
        "AAA",
        date(2023, 1, 3),
        before_market=False,
        timing_known=True,
        actual_eps=1.10,
        consensus_eps=1.00,
        surprise=0.10,
    )
    # Position enters 01-04, exits 01-06 (max_hold, hold=2) — fully closed by 01-06.
    common = {
        date(2023, 1, 2): 100.0,
        date(2023, 1, 3): 100.0,
        date(2023, 1, 4): 100.0,
        date(2023, 1, 5): 105.0,
        date(2023, 1, 6): 110.0,
        date(2023, 1, 9): 110.0,
    }
    # SHORT run ends 01-09.
    prices_short = dict(common)
    dates_short = business_days("2023-01-02", "2023-01-09")
    md_s = _FakePrices({"AAA": prices_short, "SPY": _flat_spy(dates_short)})
    res_s = PEADBacktester(
        md_s,
        _settings(hold_days=2),
        [ev],
        cost_model=CostModel(0, 0, 5, 0),
        hold_days=2,
        universe_size=1,
    ).run("2023-01-02", "2023-01-09")

    # LONG run extends to 01-13 with WILDLY different FUTURE prices (post-close).
    prices_long = dict(common)
    for d in [date(2023, 1, 10), date(2023, 1, 11), date(2023, 1, 12), date(2023, 1, 13)]:
        prices_long[d] = 999.0  # future noise that must NOT leak into the past
    dates_long = business_days("2023-01-02", "2023-01-13")
    md_l = _FakePrices({"AAA": prices_long, "SPY": _flat_spy(dates_long)})
    res_l = PEADBacktester(
        md_l,
        _settings(hold_days=2),
        [ev],
        cost_model=CostModel(0, 0, 5, 0),
        hold_days=2,
        universe_size=1,
    ).run("2023-01-02", "2023-01-13")

    n = len(res_s.equity_net)
    check(
        "equity_net prefix identical",
        res_l.equity_net[:n] == res_s.equity_net,
        f"{res_l.equity_net[:n]} vs {res_s.equity_net}",
    )
    check("equity_gross prefix identical", res_l.equity_gross[:n] == res_s.equity_gross)
    # The already-closed trade is byte-identical in both runs.
    check("same #trips", len(res_l.round_trips) == len(res_s.round_trips) == 1)
    a, b = res_l.round_trips[0], res_s.round_trips[0]
    check(
        "closed trip identical",
        (a["entry_date"], a["exit_date"], a["gross_pnl"], a["pnl"])
        == (b["entry_date"], b["exit_date"], b["gross_pnl"], b["pnl"]),
        f"{a} vs {b}",
    )


# ── threshold gating ──────────────────────────────────────────────────────────


def test_threshold_suppresses_small_surprises():
    # |surprise| 0.02 with threshold 0.03 → no signal, no trade.
    ev = EarningsEvent(
        "AAA",
        date(2023, 1, 3),
        before_market=False,
        timing_known=True,
        actual_eps=1.02,
        consensus_eps=1.00,
        surprise=0.02,
    )
    dates = business_days("2023-01-02", "2023-01-10")
    md = _FakePrices({"AAA": {d: 100.0 for d in dates}, "SPY": _flat_spy(dates)})
    bt = PEADBacktester(
        md,
        _settings(hold_days=2, threshold=0.03),
        [ev],
        cost_model=CostModel(0, 0, 5, 0),
        hold_days=2,
        universe_size=1,
    )
    res = bt.run("2023-01-02", "2023-01-10")
    check("no trades below threshold", len(res.round_trips) == 0, str(len(res.round_trips)))
    check("counted as below_threshold", res.summary["skipped"]["below_threshold"] == 1)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
