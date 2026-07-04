"""test_peadbt_wf.py — OFFLINE PEAD WALK-FORWARD tests, network-free with SYNTHETIC
events + an injected monotonic-ramp price provider.

Covers the invariants that make a pre-registered PEAD walk-forward verdict honest:
  (a) fold assignment BY ENTRY DATE is correct; OOS blocks disjoint and strictly
      AFTER their IS block; a trade whose hold spills past the window edge is
      attributed to its ENTRY fold and never double-counted;
  (b) the IS-best combo is the EXACT combo evaluated out-of-sample;
  (c) the stitched OOS curve = per-fold OOS daily $ P&L summed by calendar date
      (dollar-additive; overlapping hold-tails add, no double count);
  (d) the long/short/combined decomposition sums correctly (and, on a rising ramp,
      longs win / shorts lose — the long-bias diagnostic);
  (e) the pre-registered verdict maps actuals → PASS/FAIL incl. the <= boundary and
      None-fails cases;
  (f) a too-thin fold is SKIPPED and reported, never fabricated.

The price path is fully controlled by the fake; the fold/selection/stitch/verdict
logic under test is the real peadbt.walkforward code. No network anywhere.
"""

from __future__ import annotations

from datetime import date

from backtest.costs import CostModel
from backtest.engine import business_days
from config.settings import Settings
from peadbt.events import EarningsEvent
from peadbt.walkforward import (
    MIN_OOS_EVENTS,
    PEADWalkForward,
    _daily_dollar_pnl,
    _stitch,
    evaluate_verdict,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# small deterministic grid (keeps hold-buffers short so the synthetic calendar stays small)
GRID2 = [
    {"hold_days": 2, "surprise_threshold": 0.0},
    {"hold_days": 4, "surprise_threshold": 0.0},
]


class _RampPrices:
    """Monotonic upward ramp shared by all tickers (incl. SPY): price rises with the
    business-day index. get_closes_asof returns ONLY closes on/before end_date (no
    look-ahead). On a rising ramp, longs profit and shorts lose — exactly the
    long-bias case the decomposition must expose."""

    def __init__(self, dates: list[date], base: float = 100.0, slope: float = 0.5) -> None:
        self.dates = dates
        self.base = base
        self.slope = slope

    def _price(self, i: int) -> float:
        return self.base + self.slope * i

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
        return [float(self._price(i)) for i in range(lo, j + 1)]


def _settings() -> Settings:
    s = Settings()
    s.backtest_initial_capital = 100_000.0
    s.backtest_position_notional_pct = 0.10
    s.backtest_slippage_bps = 5.0
    s.pead_max_abs_surprise = 1.0
    return s


def _events_at(indices, dates, long_short=True) -> list[EarningsEvent]:
    """One long (T0, +5%) and one short (T1, −5%) event entered at each business-day
    index (before_market=True → entry lands exactly on dates[index])."""
    evs: list[EarningsEvent] = []
    for k in indices:
        evs.append(EarningsEvent("T0", dates[k], True, True, 1.05, 1.00, 0.05))
        if long_short:
            evs.append(EarningsEvent("T1", dates[k], True, True, 0.95, 1.00, -0.05))
    return evs


def _wf(events, dates):
    md = _RampPrices(dates)
    return PEADWalkForward(
        events=events,
        settings=_settings(),
        cost_model=CostModel(0.0, 0.0, 5.0, 0.0),
        market_data=md,
        grid=GRID2,
        universe_size=2,
    )


# ── (e) verdict mapping (pure) ────────────────────────────────────────────────


def test_verdict_mapping_boundary_and_none():
    # all pass, max DD exactly on the <= boundary → PASS
    good = {
        "net_sharpe": 0.4,
        "profit_factor": 1.10,
        "pct_positive_windows": 66.0,
        "max_drawdown": 0.25,
    }
    v = evaluate_verdict(good, max_dd=0.25)
    check("all pass incl. DD boundary", v["go"] is True, str(v["checks"]))
    dd = next(c for c in v["checks"] if c["name"].startswith("Max drawdown"))
    check("DD == bound passes (<=)", dd["passed"] is True, str(dd))

    # net Sharpe on the > boundary (equal) must FAIL (strict >)
    edge = dict(good, net_sharpe=0.3)
    v2 = evaluate_verdict(edge, max_dd=0.25)
    ns = next(c for c in v2["checks"] if c["name"] == "OOS net Sharpe")
    check("net Sharpe == threshold fails (strict >)", ns["passed"] is False and v2["go"] is False)

    # None actuals FAIL, not crash
    v3 = evaluate_verdict(
        {
            "net_sharpe": None,
            "profit_factor": None,
            "pct_positive_windows": None,
            "max_drawdown": None,
        },
        0.25,
    )
    check(
        "None fails every check", all(not c["passed"] for c in v3["checks"]) and v3["go"] is False
    )

    # a single failing check flips overall to NO-GO
    v4 = evaluate_verdict(dict(good, profit_factor=1.0), 0.25)
    check("one fail → NO-GO", v4["go"] is False)


# ── (c) stitch = per-fold daily $ P&L summed by date ──────────────────────────


def test_stitch_dollar_additive_and_overlap():
    inc = _daily_dollar_pnl(100_000.0, ["2023-01-03", "2023-01-04"], [99_995.0, 100_095.0])
    check("day0 increment = eq0−capital", abs(inc["2023-01-03"] - (-5.0)) < 1e-9, str(inc))
    check("day1 increment = diff", abs(inc["2023-01-04"] - 100.0) < 1e-9, str(inc))

    # two folds overlapping on 01-04: seg1 adds +100 there, seg2's day0 there adds 0.
    seg1 = (["2023-01-03", "2023-01-04"], [100_000.0, 100_100.0])
    seg2 = (["2023-01-04", "2023-01-05"], [100_000.0, 99_900.0])
    dates, eq = _stitch(100_000.0, [seg1, seg2])
    check(
        "equity dollar-additive w/ overlap",
        eq == [100_000.0, 100_000.0, 100_100.0, 100_000.0],
        str(eq),
    )
    check("dates align to equity length", len(dates) == len(eq), f"{len(dates)} vs {len(eq)}")


# ── (a) fold assignment by entry date; disjoint OOS; no double count; spill ────


def test_fold_assignment_disjoint_and_no_double_count():
    dates = business_days("2023-01-02", "2023-02-28")
    entry_idxs = list(range(0, 40))  # dense: fills BOTH folds' IS and OOS windows
    events = _events_at(entry_idxs, dates)
    res = _wf(events, dates).run(
        "2023-01-02", "2023-02-28", train_days=20, test_days=10, step_days=10
    )

    check("got >= 2 folds", len(res.folds) >= 2, f"{len(res.folds)}")
    # geometry: IS length, OOS strictly after IS, OOS disjoint across folds
    oos_ranges = []
    for fr in res.folds:
        f = fr.fold
        check(f"fold {f['index']} IS length", f["is_end_idx"] - f["is_start_idx"] + 1 == 20)
        check(f"fold {f['index']} OOS strictly after IS", f["oos_start_idx"] == f["is_end_idx"] + 1)
        oos_ranges.append((f["oos_start_idx"], f["oos_end_idx"]))
    for i in range(len(oos_ranges) - 1):
        check(
            f"OOS {i} disjoint from {i+1}", oos_ranges[i][1] < oos_ranges[i + 1][0], str(oos_ranges)
        )

    # n_oos_events matches events whose ENTRY index falls in the OOS window
    for fr in res.folds:
        lo, hi = fr.fold["oos_start_idx"], fr.fold["oos_end_idx"]
        expected = sum(1 for k in entry_idxs for _ in range(2) if lo <= k <= hi)  # 2 events/index
        check(
            f"fold {fr.fold['index']} n_oos_events by entry date",
            fr.n_oos_events == expected,
            f"{fr.n_oos_events} vs {expected}",
        )

    # no trade double-counted across folds (unique by ticker+entry_date+side)
    keys = [
        (t["ticker"], t["entry_date"], t["side"]) for fr in res.folds for t in fr.oos_round_trips
    ]
    check(
        "no OOS trade double-counted",
        len(keys) == len(set(keys)),
        f"{len(keys)} vs {len(set(keys))}",
    )

    # spill: a trade entered on fold0's LAST OOS day exits past the window edge, and is
    # attributed to fold0 — not to fold1.
    f0 = res.folds[0].fold
    edge_date = dates[f0["oos_end_idx"]].isoformat()
    oos_end_date = f0["oos_end"]
    spillers = [t for t in res.folds[0].oos_round_trips if t["entry_date"] == edge_date]
    check("edge event produced a trade in fold0", len(spillers) >= 1, str(edge_date))
    check(
        "that trade holds PAST the window edge",
        any(t["exit_date"] > oos_end_date for t in spillers),
        str(spillers),
    )
    in_fold1 = [t for t in res.folds[1].oos_round_trips if t["entry_date"] == edge_date]
    check("spilling trade NOT re-counted in fold1", in_fold1 == [], str(in_fold1))


# ── (b) IS-best combo is the one evaluated OOS ────────────────────────────────


def test_is_best_combo_is_the_one_evaluated_oos():
    dates = business_days("2023-01-02", "2023-02-28")
    events = _events_at(range(0, 40), dates)
    wf = _wf(events, dates)
    res = wf.run("2023-01-02", "2023-02-28", train_days=20, test_days=10, step_days=10)
    check("have folds", len(res.folds) >= 1)

    fr = res.folds[0]
    f = fr.fold
    # independently sweep the grid on the SAME IS block and take the argmax
    is_events = wf._events_in(f["is_start_idx"], f["is_end_idx"])
    metrics = [
        wf.objective(wf._run(is_events, c, f["is_start_idx"], f["is_end_idx"]).summary)
        for c in GRID2
    ]
    best_order = max(
        range(len(GRID2)),
        key=lambda o: (metrics[o] if isinstance(metrics[o], (int, float)) else float("-inf"), -o),
    )
    check(
        "best_params == IS argmax",
        fr.best_params == GRID2[best_order],
        f"{fr.best_params} vs {GRID2[best_order]} / {metrics}",
    )

    # and the recorded OOS metrics equal an independent OOS run of that SAME combo
    oos_events = wf._events_in(f["oos_start_idx"], f["oos_end_idx"])
    indep = wf._run(oos_events, fr.best_params, f["oos_start_idx"], f["oos_end_idx"])
    check(
        "OOS net Sharpe matches indep run", fr.oos.get("net_sharpe") == indep.summary.get("sharpe")
    )
    check(
        "OOS net return matches indep run",
        fr.oos.get("net_return") == indep.summary.get("total_return"),
    )


# ── (d) long/short/combined decomposition sums; longs win on a rising ramp ────


def test_decomposition_sums_and_long_bias():
    dates = business_days("2023-01-02", "2023-02-28")
    events = _events_at(range(0, 40), dates)
    res = _wf(events, dates).run(
        "2023-01-02", "2023-02-28", train_days=20, test_days=10, step_days=10
    )
    dec = res.decomposition
    combined_n = dec["combined"]["n_trades"]
    check(
        "combined trades == long + short",
        combined_n == dec["long_only"]["n_trades"] + dec["short_only"]["n_trades"],
        f"{combined_n} vs {dec['long_only']['n_trades']}+{dec['short_only']['n_trades']}",
    )
    check(
        "combined trades == all stitched round-trips",
        combined_n == res.stitched_summary["n_round_trips"],
    )
    # rising ramp → longs make money, shorts lose it (the long-bias red flag)
    check("longs win on ramp", (dec["long_only"]["net_return"] or 0) > 0, str(dec["long_only"]))
    check("shorts lose on ramp", (dec["short_only"]["net_return"] or 0) < 0, str(dec["short_only"]))
    # exposure diagnostics present and finite
    check("gross exposure reported", isinstance(res.exposure["avg_gross_exposure_pct"], float))


# ── (f) too-thin fold skipped, not fabricated ─────────────────────────────────


def test_thin_fold_is_skipped():
    dates = business_days("2023-01-02", "2023-02-28")
    # events only in indices 0..29 → fold0 OOS[20,29] populated, fold1 OOS[30,39] EMPTY.
    events = _events_at(range(0, 30), dates)
    res = _wf(events, dates).run(
        "2023-01-02", "2023-02-28", train_days=20, test_days=10, step_days=10
    )

    completed = {fr.fold["index"] for fr in res.folds}
    thin = [
        sk
        for sk in res.skipped
        if sk.get("oos_start_idx") == 30 or "too few" in str(sk.get("reason", ""))
    ]
    check("a fold with empty OOS was skipped", len(thin) >= 1, str(res.skipped))
    check(
        "skip reason names the shortfall",
        any("too few" in str(sk.get("reason", "")) for sk in res.skipped),
    )
    # fold whose OOS starts at 30 must NOT be a completed fold
    check(
        "thin fold not completed",
        all(fr.fold["oos_start_idx"] != 30 for fr in res.folds),
        str(completed),
    )
    check("MIN_OOS_EVENTS respected", MIN_OOS_EVENTS >= 1)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
