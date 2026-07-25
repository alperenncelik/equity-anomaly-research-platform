"""insiderbt/walkforward.py -- fold layout, hedge overlay, stitching and the pre-declared
split rows for the insider cluster-buy study.

Geometry MATCHES peadmc: rolling IS(252) -> embargo(5) -> OOS(126), step 126, via
statarb.walkforward.generate_folds; entry-date fold attribution. There are NO free parameters in
this study (hold is a single fixed 60, the signal has no threshold), so the IS block SELECTS
NOTHING. The folds therefore serve two purposes only: OOS bookkeeping, and proving that no event
is scored on a date the walk-forward had not yet reached. Events whose entry falls in the first
train block or in an embargo gap belong to NO OOS block and are EXCLUDED from the stitched curve
-- counted, not quietly dropped.

The hedge is peadbt.hedged_equity (imported): each day short SPY notional equal to the book's net
exposure entering the day (beta-1 neutralization). Profit factor on the hedged curve is
peadbt.daily_profit_factor, because a continuous overlay is not a discrete round trip -- the same
reason peadmc switches PF for its hedged headline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from analytics import metrics as M
from backtest.engine import business_days
from insiderbt.design import (
    EMBARGO_DAYS,
    STEP_DAYS,
    TEST_DAYS,
    TRAIN_DAYS,
)
from insiderbt.engine import InsiderBacktester
from peadbt.market_adjusted import trailing_beta
from peadbt.walkforward import daily_profit_factor, hedged_equity, net_exposure_series
from statarb.walkforward import generate_folds


def _stitch(capital: float, segments) -> tuple[list[str], list[float]]:
    """Dollar-additive stitch (mirrors peadbt/peadmc): sum per-ISO-date $ increments across folds
    into one curve seeded at `capital`. Overlapping hold-tails of disjoint trade sets just add."""
    daily: dict[str, float] = {}
    for dates, equity in segments:
        for i in range(1, len(dates)):
            d = str(dates[i])
            daily[d] = daily.get(d, 0.0) + float(equity[i] - equity[i - 1])
    out_dates = sorted(daily)
    eq = [float(capital)]
    for d in out_dates:
        eq.append(eq[-1] + daily[d])
    if not out_dates:
        return [], []
    return out_dates, eq[1:]


def monthly_returns(dates_iso, equity) -> list[dict]:
    """Compound the daily $ increments of an equity curve into calendar-month returns."""
    if len(dates_iso) < 2:
        return []
    by_month: dict[str, list[float]] = {}
    for i in range(1, len(dates_iso)):
        prev = float(equity[i - 1])
        if prev == 0.0:
            continue
        r = float(equity[i] - equity[i - 1]) / prev
        by_month.setdefault(str(dates_iso[i])[:7], []).append(r)
    out = []
    for ym in sorted(by_month):
        c = 1.0
        for r in by_month[ym]:
            c *= 1.0 + r
        out.append({"month": ym, "ret": c - 1.0})
    return out


@dataclass
class BookResult:
    dates: list[str] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_hedged_net: list[float] = field(default_factory=list)
    equity_hedged_gross: list[float] = field(default_factory=list)
    round_trips: list[dict] = field(default_factory=list)
    raw_summary: dict = field(default_factory=dict)


class InsiderWalkForward:
    """Runs the long book, applies the SPY hedge, and reports metrics on identical rows."""

    def __init__(self, market_data, tier_of, adv_of, *, capital, notional_pct, hold_days,
                 max_gross_exposure, benchmark="SPY") -> None:
        self.md = market_data
        self.tier_of = tier_of
        self.adv_of = adv_of
        self.capital = float(capital)
        self.notional_pct = float(notional_pct)
        self.hold_days = int(hold_days)
        self.max_gross = max_gross_exposure
        self.benchmark = benchmark
        self._spy_memo: dict[str, float | None] = {}

    # -- SPY ------------------------------------------------------------------
    def spy_close(self, d) -> float | None:
        k = str(d)[:10]
        if k not in self._spy_memo:
            try:
                bars = self.md.get_bars_asof(self.benchmark, date.fromisoformat(k), 5)
                px = bars[-1].get("adj_close") if bars else None
                self._spy_memo[k] = float(px) if px else None
            except Exception:
                self._spy_memo[k] = None
        return self._spy_memo[k]

    def spy_returns(self, dates) -> list[float]:
        out = [0.0]
        for i in range(1, len(dates)):
            a, b = self.spy_close(dates[i - 1]), self.spy_close(dates[i])
            out.append((b / a - 1.0) if (a and b and a > 0) else 0.0)
        return out

    # -- one book -------------------------------------------------------------
    def run_book(self, events, start, end, cost_model) -> BookResult:
        bt = InsiderBacktester(
            self.md, events, cost_model, self.tier_of, self.adv_of,
            hold_days=self.hold_days, notional_pct=self.notional_pct, capital=self.capital,
            max_gross_exposure=self.max_gross,
        )
        r = bt.run(start, end)
        exp = net_exposure_series(r.dates, r.round_trips)
        spc = [self.spy_close(d) for d in r.dates]
        return BookResult(
            dates=r.dates, equity_net=r.equity_net, equity_gross=r.equity_gross,
            equity_hedged_net=hedged_equity(r.dates, r.equity_net, exp, spc, self.capital),
            equity_hedged_gross=hedged_equity(r.dates, r.equity_gross, exp, spc, self.capital),
            round_trips=r.round_trips, raw_summary=r.summary,
        )

    # -- folds ----------------------------------------------------------------
    def fold_layout(self, start, end):
        dates = business_days(start, end)
        folds, skipped = generate_folds(
            dates, date.fromisoformat(str(start)[:10]), train_days=TRAIN_DAYS,
            test_days=TEST_DAYS, step_days=STEP_DAYS, embargo_days=EMBARGO_DAYS,
        )
        return dates, folds, skipped

    def stitched_oos(self, events, start, end, cost_model) -> dict:
        """Run each fold's OOS event subset and stitch dollar-additively.

        An event is attributed to the fold whose OOS index block contains its ENTRY index; its
        whole hold is scored there. Events outside every OOS block are reported, not hidden.
        """
        import bisect

        dates, folds, skipped = self.fold_layout(start, end)
        entry_idx = {}
        for ev in events:
            i = bisect.bisect_right(dates, ev.event_date)
            entry_idx[id(ev)] = i if i < len(dates) - 1 else None

        seg_net, seg_gross = [], []
        per_fold = []
        used = 0
        for fold in folds:
            lo, hi = fold.oos_start_idx, fold.oos_end_idx
            sub = [ev for ev in events
                   if entry_idx[id(ev)] is not None and lo <= entry_idx[id(ev)] <= hi]
            if not sub:
                per_fold.append({"fold": fold.to_dict(), "n_events": 0, "net_return": None})
                continue
            used += len(sub)
            br = self.run_book(sub, start, end, cost_model)
            seg_net.append((br.dates, br.equity_hedged_net))
            seg_gross.append((br.dates, br.equity_hedged_gross))
            per_fold.append({
                "fold": fold.to_dict(), "n_events": len(sub),
                "net_return": M.total_return(br.equity_hedged_net),
                "n_round_trips": len(br.round_trips),
            })
        dn, en = _stitch(self.capital, seg_net)
        _, eg = _stitch(self.capital, seg_gross)
        n_outside = sum(1 for ev in events
                        if entry_idx[id(ev)] is None
                        or not any(f.oos_start_idx <= entry_idx[id(ev)] <= f.oos_end_idx
                                   for f in folds))
        return {
            "dates": dn, "equity_net": en, "equity_gross": eg, "per_fold": per_fold,
            "n_folds": len(folds), "folds_skipped": skipped,
            "n_events_in_oos": used, "n_events_outside_any_oos": n_outside,
            "geometry": {"train_days": TRAIN_DAYS, "embargo_days": EMBARGO_DAYS,
                         "test_days": TEST_DAYS, "step_days": STEP_DAYS,
                         "attribution": "entry_date"},
        }

    # -- metrics --------------------------------------------------------------
    def summarize(self, dates, equity, *, round_trips=None) -> dict:
        """Net table on IDENTICAL rows: the SPY return at row i uses the same two dates as the
        book increment at row i, so the beta is aligned by construction (cashprof/peadmc rule)."""
        if len(dates) < 2:
            return {"net_sharpe": None, "note": "fewer than 2 rows"}
        ret = M.daily_return(equity)
        spy = self.spy_returns(dates)
        months = monthly_returns(dates, equity)
        pos = [m for m in months if m["ret"] > 0]
        out = {
            "n_days": len(dates),
            "net_sharpe": M.sharpe(ret),
            "net_total_return": M.total_return(equity),
            "max_drawdown": M.max_drawdown(equity),
            "profit_factor_daily": daily_profit_factor(equity),
            "sortino": M.sortino(ret),
            # Pass the FULL series: trailing_beta aligns from the END, which is what pairs
            # ret[i] (the dates[i]->dates[i+1] step) with spy[i+1] (the same step). Slicing both
            # to [:n] first would defeat that and pair each book return with the PREVIOUS day's
            # market return -- an off-by-one that leaves a near-zero-beta curve looking fine while
            # destroying the beta of a curve that actually has market exposure. peadmc calls it
            # exactly this way.
            "aligned_beta": trailing_beta(list(ret), list(spy)),
            "n_months": len(months),
            "pct_positive_months": (100.0 * len(pos) / len(months)) if months else None,
            "first_date": dates[0], "last_date": dates[-1],
        }
        if round_trips is not None:
            out["profit_factor_trades"] = M.profit_factor(round_trips)
            out["win_rate"] = M.win_rate(round_trips)
            out["n_round_trips"] = len(round_trips)
        return out

    def window_slice_summary(self, dates, equity, lo_iso, hi_iso) -> dict:
        """Metrics on the sub-window [lo, hi] of an existing curve (calendar-leg convention:
        the book's RETURNS during the window, as peadmc's BEAR_LEGS rows are computed)."""
        idx = [i for i, d in enumerate(dates) if lo_iso <= str(d)[:10] <= hi_iso]
        if len(idx) < 2:
            return {"net_sharpe": None, "n_days": len(idx),
                    "note": "too few rows in window"}
        lo, hi = idx[0], idx[-1]
        sub_dates = dates[lo:hi + 1]
        sub_eq = [equity[i] for i in range(lo, hi + 1)]
        s = self.summarize(sub_dates, sub_eq)
        s["window"] = [lo_iso, hi_iso]
        return s
