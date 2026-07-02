"""test_peadbt_hedge.py — OFFLINE tests for the PEAD walk-forward SPY market hedge
(Task 2) and market-exposure recompute (Task 1). Network-free, synthetic.

Covers:
  (a) net_exposure_series — signed live entry-notional per date (long +, short −);
  (b) hedged_equity — a PURE-BETA book (book P&L == exposure·SPY move) is flattened by
      the beta-1 hedge, while ALPHA on top is preserved (the whole point);
  (c) daily_profit_factor — up/down daily-P&L ratio, None when there are no down days;
  (d) integration — spy_hedge=True populates market_split + hedged_summary +
      hedged_verdict; spy_hedge=False leaves the unhedged result byte-identical.

Prices are fully controlled; the hedge/exposure logic under test is the real
peadbt.walkforward code. No network anywhere.
"""

from __future__ import annotations

from datetime import date

from backtest.costs import CostModel
from backtest.engine import business_days
from config.settings import Settings
from peadbt.events import EarningsEvent
from peadbt.walkforward import (
    PEADWalkForward,
    daily_profit_factor,
    hedged_equity,
    net_exposure_series,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── (a) net exposure ──────────────────────────────────────────────────────────


def test_net_exposure_series():
    trips = [
        {
            "entry_date": "2023-01-02",
            "exit_date": "2023-01-04",
            "side": "long",
            "entry_notional": 1000.0,
        },
        {
            "entry_date": "2023-01-03",
            "exit_date": "2023-01-05",
            "side": "short",
            "entry_notional": 500.0,
        },
    ]
    dates = ["2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05", "2023-01-06"]
    exp = net_exposure_series(dates, trips)
    check("net exposure per date", exp == [1000.0, 500.0, 500.0, -500.0, 0.0], str(exp))


# ── (b) hedge neutralizes beta, preserves alpha ───────────────────────────────


def test_hedge_flattens_pure_beta():
    # Net long $10k every day; SPY rises. A PURE-BETA book earns exactly exposure·SPY
    # move each step → the beta-1 hedge should flatten it to its starting equity.
    dates = ["d0", "d1", "d2", "d3"]
    spy = [100.0, 101.0, 102.0, 103.0]
    exp = [10_000.0, 10_000.0, 10_000.0, 10_000.0]
    cap = 100_000.0
    book = [cap]
    for i in range(1, len(dates)):
        book.append(book[-1] + exp[i - 1] * (spy[i] / spy[i - 1] - 1.0))  # pure beta
    hedged = hedged_equity(dates, book, exp, spy, cap)
    check("book actually moved (beta)", book[-1] > cap + 200, str(book))
    check("hedge flattens to start", all(abs(h - cap) < 1e-6 for h in hedged), str(hedged))


def test_hedge_preserves_alpha():
    # Same beta book but +$50 idiosyncratic alpha per step on top → hedge removes the
    # beta, keeps the 3×$50 alpha.
    dates = ["d0", "d1", "d2", "d3"]
    spy = [100.0, 101.0, 102.0, 103.0]
    exp = [10_000.0, 10_000.0, 10_000.0, 10_000.0]
    cap = 100_000.0
    book = [cap]
    for i in range(1, len(dates)):
        book.append(book[-1] + exp[i - 1] * (spy[i] / spy[i - 1] - 1.0) + 50.0)
    hedged = hedged_equity(dates, book, exp, spy, cap)
    check("hedged keeps only alpha", abs(hedged[-1] - (cap + 150.0)) < 1e-6, str(hedged[-1]))


def test_daily_profit_factor():
    check("PF from daily pnl", abs(daily_profit_factor([100, 110, 105, 115]) - 4.0) < 1e-9)
    check("PF None with no down days", daily_profit_factor([100, 101, 102]) is None)
    check("PF None too short", daily_profit_factor([100]) is None)


# ── (d) integration: fields populate; off == byte-identical unhedged ──────────

GRID2 = [
    {"hold_days": 2, "surprise_threshold": 0.0},
    {"hold_days": 4, "surprise_threshold": 0.0},
]


class _RampPrices:
    def __init__(self, dates: list[date]) -> None:
        self.dates = dates

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
        j = None
        for i, d in enumerate(self.dates):
            if d <= end:
                j = i
            else:
                break
        if j is None:
            return []
        lo = max(0, j - lookback_days + 1)
        # SPY drifts a bit differently from names so beta/split are well-defined
        base = 400.0 if ticker == "SPY" else 100.0
        return [float(base + 0.5 * i) for i in range(lo, j + 1)]


def _settings() -> Settings:
    s = Settings()
    s.backtest_initial_capital = 100_000.0
    s.backtest_position_notional_pct = 0.10
    s.backtest_slippage_bps = 5.0
    s.pead_max_abs_surprise = 1.0
    return s


def _events(dates) -> list[EarningsEvent]:
    evs = []
    for k in range(0, 40):
        evs.append(EarningsEvent("T0", dates[k], True, True, 1.05, 1.00, 0.05))
        evs.append(EarningsEvent("T1", dates[k], True, True, 0.95, 1.00, -0.05))
    return evs


def _run(spy_hedge: bool):
    dates = business_days("2023-01-02", "2023-02-28")
    wf = PEADWalkForward(
        events=_events(dates),
        settings=_settings(),
        cost_model=CostModel(0.0, 0.0, 5.0, 0.0),
        market_data=_RampPrices(dates),
        grid=GRID2,
        spy_hedge=spy_hedge,
        universe_size=2,
    )
    return wf.run("2023-01-02", "2023-02-28", train_days=20, test_days=10, step_days=10)


def test_market_split_always_present():
    res = _run(spy_hedge=False)
    ms = res.market_split
    check("market_split populated", bool(ms) and "daily" in ms, str(list(ms)))
    check(
        "daily has up/down buckets", "spy_up_days" in ms["daily"] and "spy_down_days" in ms["daily"]
    )


def test_hedge_fields_populate_when_on():
    res = _run(spy_hedge=True)
    check("hedged_summary populated", bool(res.hedged_summary), str(list(res.hedged_summary)))
    check("hedge label", res.hedged_summary.get("hedge") == "beta1_spy_short")
    check(
        "hedged_verdict has checks+go",
        "checks" in res.hedged_verdict and "go" in res.hedged_verdict,
    )
    check("hedged equity curve present", len(res.stitched_equity_hedged) >= 2)
    check("hedged market_split present", "market_split" in res.hedged_summary)


def test_hedge_off_is_byte_identical_unhedged():
    off, on = _run(spy_hedge=False), _run(spy_hedge=True)
    check("no hedged_summary when off", off.hedged_summary == {})
    check("no hedged equity when off", off.stitched_equity_hedged == [])
    # the UNHEDGED result (verdict + headline) is untouched by the flag
    check(
        "unhedged verdict unchanged",
        off.verdict == on.verdict,
        f"{off.verdict.get('go')} vs {on.verdict.get('go')}",
    )
    check(
        "unhedged net Sharpe unchanged",
        off.stitched_summary.get("net_sharpe") == on.stitched_summary.get("net_sharpe"),
    )
    check("unhedged equity unchanged", off.stitched_equity_net == on.stitched_equity_net)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
