"""peadbt/walkforward.py — OFFLINE, dev-only PRE-REGISTERED WALK-FORWARD validation
of the event-driven PEAD backtest. The honest out-of-sample test of whether the
EPS-surprise drift edge is real or an in-sample / bull-market mirage.

Additive: it REUSES peadbt.engine.PEADBacktester UNCHANGED — each fold just runs the
real engine over a FILTERED event list with chosen params (no subclass needed; the
engine already takes an events list). Never touches live trading; the scheduler
never imports it.

Folds (assignment by EVENT ENTRY DATE, not calendar equity)
-----------------------------------------------------------
Rolling train/test over the business-day calendar (anchored=False). An event belongs
to exactly ONE fold — the one whose window contains its ENTRY date (report-date close
for BeforeMarket, next close otherwise; computed once, combo-independent). IS = events
ENTERED in the IS window; OOS = events ENTERED in the OOS window. A trade runs its
FULL hold horizon even if the exit spills past the window edge (that is just holding,
not look-ahead): each fold's engine run is given a BUFFERED end date so positions
unwind naturally, and the P&L is attributed to the ENTRY fold. OOS windows are
strictly after their IS window; nothing is counted twice.

Grid / selection
----------------
Small fixed grid hold_days ∈ {10,20,40,60} × surprise_threshold ∈ {0.0,0.05}. Per
fold: run every combo over IS-entered events, pick IS-best by a pluggable objective
(default IS net Sharpe), then evaluate ONLY that combo on OOS-entered events. No state
crosses folds except the chosen params.

Stitch / verdict
----------------
Per-fold OOS daily DOLLAR P&L is summed by calendar date into ONE stitched OOS equity
curve (the fixed-notional-per-event book is dollar-additive; disjoint trade sets mean
overlapping hold-tails simply add — no double count). Aggregate net/gross Sharpe,
return, profit factor, hit rate, turnover/exposure, max DD, and beta vs SPY via
analytics/metrics + benchmark_comparison (reused). The stitched OOS is checked against
PRE-REGISTERED thresholds fixed BELOW (no goalpost moving).

No fabrication: a fold with too few IS/OOS events is SKIPPED and reported, never
guessed. Native floats / JSON-safe (undefined → None).
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Callable, Optional

from analytics import metrics as M
from analytics.performance import benchmark_comparison
from backtest.costs import CostModel
from backtest.engine import business_days
from peadbt.engine import PEADBacktester, _direction
from peadbt.events import EarningsEvent, entry_index
from peadbt.market_adjusted import bucket_by_spy_sign, monthly_split, trailing_beta
from statarb.walkforward import Fold, generate_folds  # reuse tested fold geometry

log = logging.getLogger(__name__)

# Small, FIXED grid — deliberately tiny to avoid overfitting the search itself.
DEFAULT_GRID: list[dict] = [
    {"hold_days": h, "surprise_threshold": t} for h in (10, 20, 40, 60) for t in (0.0, 0.05)
]

# ── PRE-REGISTERED verdict thresholds (fixed before any run; do not move) ──────
# (direction, threshold). ">" = actual must exceed; "<=" = actual must be at most.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
DEFAULT_MAX_DD = 0.25  # max-drawdown bound (magnitude); overridable via --max-dd

# A fold with fewer than these many IS / OOS entered events is not trustworthy —
# SKIPPED and reported (never guessed). Events are sparse; keep these modest.
MIN_IS_EVENTS = 10
MIN_OOS_EVENTS = 5

# Extra business days appended to a window run so a max-hold position entered on the
# last window day can still complete its full horizon before the run ends.
HOLD_BUFFER_DAYS = 5


def is_net_sharpe(summary: dict) -> Optional[float]:
    """Default objective: a fold's IS NET Sharpe (after costs). None sorts last."""
    return summary.get("sharpe")


def is_net_return(summary: dict) -> Optional[float]:
    return summary.get("total_return")


OBJECTIVES: dict[str, Callable[[dict], Optional[float]]] = {
    "net_sharpe": is_net_sharpe,
    "net_return": is_net_return,
}


# ── the pre-registered verdict (pure + testable) ──────────────────────────────


def evaluate_verdict(stats: dict, max_dd: float = DEFAULT_MAX_DD) -> dict:
    """Map stitched-OOS actuals to PASS/FAIL against the PRE-REGISTERED thresholds
    and an overall GO/NO-GO. Pure — thresholds come from the module constants (+ the
    max_dd bound). A None actual FAILS its check; max drawdown uses a <= boundary."""
    checks: list[dict] = []

    def add(name: str, actual, direction: str, threshold: float) -> None:
        if actual is None:
            passed = False
        elif direction == ">":
            passed = actual > threshold
        else:  # "<="
            passed = actual <= threshold
        checks.append(
            {
                "name": name,
                "actual": actual,
                "direction": direction,
                "threshold": threshold,
                "passed": bool(passed),
            }
        )

    add("OOS net Sharpe", stats.get("net_sharpe"), *THRESHOLDS["net_sharpe"])
    add("OOS profit factor", stats.get("profit_factor"), *THRESHOLDS["profit_factor"])
    add(
        "Positive OOS windows %",
        stats.get("pct_positive_windows"),
        *THRESHOLDS["pct_positive_windows"],
    )
    add("Max drawdown (net)", stats.get("max_drawdown"), "<=", max_dd)

    return {"checks": checks, "go": all(c["passed"] for c in checks)}


# ── result containers ─────────────────────────────────────────────────────────


@dataclass
class FoldResult:
    fold: dict
    best_params: dict
    is_metric: Optional[float]  # IS objective value of the chosen combo
    n_is_events: int
    n_oos_events: int
    oos: dict  # compact OOS metrics (net/gross Sharpe, returns, PF, hit rate, DD, ...)
    # in-memory OOS series (for stitching + tests); omitted from to_dict()
    oos_dates: list[str] = field(default_factory=list)
    oos_equity_gross: list[float] = field(default_factory=list)
    oos_equity_net: list[float] = field(default_factory=list)
    oos_round_trips: list[dict] = field(default_factory=list)
    long_dates: list[str] = field(default_factory=list)
    long_equity_net: list[float] = field(default_factory=list)
    long_round_trips: list[dict] = field(default_factory=list)
    short_dates: list[str] = field(default_factory=list)
    short_equity_net: list[float] = field(default_factory=list)
    short_round_trips: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "fold": self.fold,
            "best_params": self.best_params,
            "is_metric": self.is_metric,
            "n_is_events": self.n_is_events,
            "n_oos_events": self.n_oos_events,
            "oos": self.oos,
        }


@dataclass
class PEADWalkForwardResult:
    objective: str
    grid: list[dict]
    train_days: int
    test_days: int
    step_days: int
    max_dd_bound: float
    folds: list[FoldResult] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    stitched_dates: list[str] = field(default_factory=list)
    stitched_equity_gross: list[float] = field(default_factory=list)
    stitched_equity_net: list[float] = field(default_factory=list)
    stitched_summary: dict = field(default_factory=dict)
    decomposition: dict = field(default_factory=dict)
    exposure: dict = field(default_factory=dict)
    distribution: dict = field(default_factory=dict)
    param_stability: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    # Task 1: the validated book's real market exposure (beta + SPY up/down split),
    # always computed. Task 2: the optional SPY-hedged evaluation (only when spy_hedge).
    market_split: dict = field(default_factory=dict)
    stitched_equity_hedged: list[float] = field(default_factory=list)
    hedged_summary: dict = field(default_factory=dict)
    hedged_verdict: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["folds"] = [fr.to_dict() for fr in self.folds]
        return d


def _oos_metrics(summary: dict, n_is: int, n_oos: int) -> dict:
    g = summary.get("gross") or {}
    return {
        "net_sharpe": summary.get("sharpe"),
        "gross_sharpe": g.get("sharpe"),
        "net_return": summary.get("total_return"),
        "gross_return": g.get("total_return"),
        "profit_factor": summary.get("profit_factor"),
        "hit_rate": summary.get("win_rate"),
        "max_drawdown": summary.get("max_drawdown"),
        "n_trades": summary.get("n_round_trips"),
        "n_days": summary.get("n_days"),
        "n_is_events": n_is,
        "n_oos_events": n_oos,
    }


# ── dollar-P&L stitching (fixed-notional book → additive, not compounded) ─────


def _daily_dollar_pnl(capital: float, dates: list[str], equity: list[float]) -> dict:
    """One fold segment's per-date $ P&L increments vs. a `capital` baseline. Day 0's
    increment captures the deviation from capital (e.g. day-0 entry costs); later days
    are simple diffs. Keyed by ISO date so folds sum by calendar date."""
    inc: dict[str, float] = {}
    if not dates:
        return inc
    inc[dates[0]] = float(equity[0] - capital)
    for i in range(1, len(dates)):
        inc[dates[i]] = inc.get(dates[i], 0.0) + float(equity[i] - equity[i - 1])
    return inc


def _stitch(
    capital: float, segments: list[tuple[list[str], list[float]]]
) -> tuple[list[str], list[float]]:
    """Sum per-fold daily $ P&L by calendar date into ONE equity curve seeded at
    `capital`. segments = [(dates, equity), ...]. Disjoint trade sets → overlapping
    hold-tails simply add (no double count). Returns (dates, equity) with EQUAL
    length: a capital-seed point on the first date, then one point per calendar date
    (so total_return = final/capital − 1, matching the statarb stitch shape)."""
    agg: dict[str, float] = defaultdict(float)
    for dates, eq in segments:
        for d, v in _daily_dollar_pnl(capital, dates, eq).items():
            agg[d] += v
    if not agg:
        return [], []
    dates_sorted = sorted(agg)
    curve = [float(capital)]
    for d in dates_sorted:
        curve.append(curve[-1] + agg[d])
    return [dates_sorted[0]] + dates_sorted, curve


# ── SPY market hedge (pure; prices passed in) ─────────────────────────────────


def net_exposure_series(dates: list[str], trips: list[dict]) -> list[float]:
    """Net signed entry-notional ($) of positions live on each date — long +, short −;
    live = entry_date <= date <= exit_date. This is the book's true directional market
    exposure to neutralize. PURE (no prices)."""
    out: list[float] = []
    for d in dates:
        net = 0.0
        for t in trips:
            if t["entry_date"] <= d <= t["exit_date"]:
                notional = float(t.get("entry_notional") or 0.0)
                net += notional if t.get("side") == "long" else -notional
        out.append(net)
    return out


def hedged_equity(
    dates: list[str],
    book_equity: list[float],
    exposure: list[float],
    spy_closes: list[Optional[float]],
    capital: float,
) -> list[float]:
    """Overlay a daily SPY hedge on ONE fold's book equity: each day SHORT SPY notional
    equal to the book's net exposure ENTERING the day (beta-1 neutralization). Returns
    a hedged equity curve aligned to `dates`. PURE — prices are passed in.

        hedge P&L(i) = − exposure(i−1) · [ SPY(i)/SPY(i−1) − 1 ]

    A missing SPY close makes that step's hedge return 0 (never fabricated)."""
    if not dates:
        return []
    hedged = [float(book_equity[0])]
    for i in range(1, len(dates)):
        book_incr = float(book_equity[i] - book_equity[i - 1])
        prev_c, cur_c = spy_closes[i - 1], spy_closes[i]
        spy_ret = (cur_c / prev_c - 1.0) if (prev_c and cur_c and prev_c > 0) else 0.0
        hedge_pnl = -float(exposure[i - 1]) * spy_ret
        hedged.append(hedged[-1] + book_incr + hedge_pnl)
    return hedged


def daily_profit_factor(equity: list[float]) -> Optional[float]:
    """Profit factor from DAILY P&L increments of an equity curve: Σ(up days) /
    |Σ(down days)|. None if there are no down days. Used for the HEDGED book, whose
    continuous SPY overlay is not a discrete round-trip (so trade-based PF, which the
    unhedged verdict keeps, does not apply)."""
    if len(equity) < 2:
        return None
    ups = downs = 0.0
    for i in range(1, len(equity)):
        d = equity[i] - equity[i - 1]
        if d > 0:
            ups += d
        elif d < 0:
            downs += -d
    return float(ups / downs) if downs > 0 else None


# ── harness ──────────────────────────────────────────────────────────────────


class PEADWalkForward:
    def __init__(
        self,
        events: list[EarningsEvent],
        settings,
        cost_model: Optional[CostModel] = None,
        market_data=None,
        benchmark: str = "SPY",
        *,
        grid: Optional[list[dict]] = None,
        objective: Optional[Callable[[dict], Optional[float]]] = None,
        objective_name: str = "net_sharpe",
        notional_pct: Optional[float] = None,
        capital: Optional[float] = None,
        max_positions: Optional[int] = None,
        max_gross_exposure: Optional[float] = None,
        spy_hedge: bool = False,
        universe_source: str = "pead_universe.txt",
        universe_size: Optional[int] = None,
    ) -> None:
        self.events = list(events)
        self.s = settings
        self.cost = cost_model or CostModel.from_settings(settings)
        self.md = market_data
        self.benchmark = benchmark
        self.grid = grid if grid is not None else DEFAULT_GRID
        self.objective = objective or OBJECTIVES.get(objective_name, is_net_sharpe)
        self.objective_name = objective_name
        self.notional_pct = float(
            settings.backtest_position_notional_pct if notional_pct is None else notional_pct
        )
        self.capital = float(settings.backtest_initial_capital if capital is None else capital)
        self.max_positions = max_positions
        self.max_gross_exposure = (
            settings.pead_max_gross_exposure if max_gross_exposure is None else max_gross_exposure
        )
        self.spy_hedge = bool(spy_hedge)
        self.universe_source = universe_source
        self.universe_size = universe_size
        self.dates: list[date] = []
        self._assigned: list[tuple[EarningsEvent, int]] = []
        self._spy_close_memo: dict[str, Optional[float]] = {}

    # ── point-in-time SPY close per stitched/fold date (memoized) ────────────
    def _spy_close(self, d: str) -> Optional[float]:
        if self.md is None:
            return None
        if d not in self._spy_close_memo:
            try:
                closes = self.md.get_closes_asof(self.benchmark, date.fromisoformat(d), 5)
                self._spy_close_memo[d] = float(closes[-1]) if closes else None
            except Exception as e:  # best-effort; a missing close → hedge/return 0
                log.debug("[pead-wf] SPY close unavailable %s: %s", d, e)
                self._spy_close_memo[d] = None
        return self._spy_close_memo[d]

    def _spy_returns(self, dates: list[str]) -> list[float]:
        """Consecutive SPY returns aligned to `dates` (len = len(dates) − 1, matching
        M.daily_return). A missing close on either side → 0.0 for that step."""
        closes = [self._spy_close(d) for d in dates]
        rets: list[float] = []
        for i in range(1, len(dates)):
            p, c = closes[i - 1], closes[i]
            rets.append((c / p - 1.0) if (p and c and p > 0) else 0.0)
        return rets

    # ── engine run over a filtered event list + params (engine UNCHANGED) ────
    def _run(self, events: list[EarningsEvent], params: dict, start_idx: int, end_idx: int):
        run_end = min(len(self.dates) - 1, end_idx + int(params["hold_days"]) + HOLD_BUFFER_DAYS)
        eng = PEADBacktester(
            market_data=self.md,
            settings=self.s,
            events=events,
            cost_model=self.cost,
            benchmark=self.benchmark,
            surprise_threshold=params["surprise_threshold"],
            hold_days=params["hold_days"],
            notional_pct=self.notional_pct,
            capital=self.capital,
            max_positions=self.max_positions,
            max_gross_exposure=self.max_gross_exposure,
            universe_source=self.universe_source,
            universe_size=self.universe_size,
        )
        return eng.run(self.dates[start_idx], self.dates[run_end])

    def _events_in(self, lo: int, hi: int) -> list[EarningsEvent]:
        return [e for e, idx in self._assigned if lo <= idx <= hi]

    def _select_is_best(self, fold: Fold, is_events: list[EarningsEvent]):
        """Sweep the grid over IS-entered events; return (best_combo, IS objective).
        None objectives sort last; ties break by grid order (stable)."""
        best = None  # (sortable, -order, combo, raw_metric)
        for order, combo in enumerate(self.grid):
            res = self._run(is_events, combo, fold.is_start_idx, fold.is_end_idx)
            metric = self.objective(res.summary)
            sortable = (
                metric
                if isinstance(metric, (int, float)) and not isinstance(metric, bool)
                else float("-inf")
            )
            cand = (sortable, -order, combo, metric)
            if best is None or cand[:2] > best[:2]:
                best = cand
        if best is None:
            return None, None
        return best[2], best[3]

    def run(
        self,
        start,
        end,
        train_days: int = 252,
        test_days: int = 126,
        step_days: int = 126,
        max_dd: float = DEFAULT_MAX_DD,
    ) -> PEADWalkForwardResult:
        self.dates = business_days(start, end)
        # Assign each event its (combo-independent) global entry-day index, once.
        self._assigned = []
        for e in self.events:
            idx = entry_index(e.report_date, e.before_market, self.dates)
            if idx is not None and idx < len(self.dates) - 1:  # last-day entries un-enterable
                self._assigned.append((e, idx))

        folds, skipped = generate_folds(self.dates, start, train_days, test_days, step_days)
        out = PEADWalkForwardResult(
            objective=self.objective_name,
            grid=list(self.grid),
            train_days=train_days,
            test_days=test_days,
            step_days=step_days,
            max_dd_bound=float(max_dd),
            skipped=list(skipped),
        )
        if not folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return out

        for fold in folds:
            is_events = self._events_in(fold.is_start_idx, fold.is_end_idx)
            oos_events = self._events_in(fold.oos_start_idx, fold.oos_end_idx)
            if len(is_events) < MIN_IS_EVENTS or len(oos_events) < MIN_OOS_EVENTS:
                out.skipped.append(
                    {
                        **fold.to_dict(),
                        "n_is_events": len(is_events),
                        "n_oos_events": len(oos_events),
                        "reason": (
                            f"too few events (IS {len(is_events)}<{MIN_IS_EVENTS} or "
                            f"OOS {len(oos_events)}<{MIN_OOS_EVENTS}) — skipped, not fabricated"
                        ),
                    }
                )
                continue

            best_combo, is_metric = self._select_is_best(fold, is_events)
            if best_combo is None:
                out.skipped.append({**fold.to_dict(), "reason": "no usable IS objective"})
                continue

            # Evaluate ONLY the IS-best combo out-of-sample (the honest test).
            oos = self._run(oos_events, best_combo, fold.oos_start_idx, fold.oos_end_idx)
            if len(oos.equity_net) < 2:
                out.skipped.append({**fold.to_dict(), "reason": "OOS block has < 2 equity points"})
                continue

            # Long-only / short-only decomposition (same combo, side-filtered events).
            thr = best_combo["surprise_threshold"]
            longs = [e for e in oos_events if _direction(e.surprise, thr) == "long"]
            shorts = [e for e in oos_events if _direction(e.surprise, thr) == "short"]
            oos_long = self._run(longs, best_combo, fold.oos_start_idx, fold.oos_end_idx)
            oos_short = self._run(shorts, best_combo, fold.oos_start_idx, fold.oos_end_idx)

            out.folds.append(
                FoldResult(
                    fold=fold.to_dict(),
                    best_params=dict(best_combo),
                    is_metric=is_metric,
                    n_is_events=len(is_events),
                    n_oos_events=len(oos_events),
                    oos=_oos_metrics(oos.summary, len(is_events), len(oos_events)),
                    oos_dates=list(oos.dates),
                    oos_equity_gross=list(oos.equity_gross),
                    oos_equity_net=list(oos.equity_net),
                    oos_round_trips=list(oos.round_trips),
                    long_dates=list(oos_long.dates),
                    long_equity_net=list(oos_long.equity_net),
                    long_round_trips=list(oos_long.round_trips),
                    short_dates=list(oos_short.dates),
                    short_equity_net=list(oos_short.equity_net),
                    short_round_trips=list(oos_short.round_trips),
                )
            )

        self._aggregate(out, max_dd)
        return out

    # ── stitch → aggregate → decomposition/exposure/distribution → verdict ───
    def _aggregate(self, out: PEADWalkForwardResult, max_dd: float) -> None:
        if not out.folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return

        # combined stitched net + gross equity
        dates_n, eq_n = _stitch(
            self.capital, [(fr.oos_dates, fr.oos_equity_net) for fr in out.folds]
        )
        _dg, eq_g = _stitch(self.capital, [(fr.oos_dates, fr.oos_equity_gross) for fr in out.folds])
        trips = [t for fr in out.folds for t in fr.oos_round_trips]
        ret_n = M.daily_return(eq_n)
        ret_g = M.daily_return(eq_g)

        # exposure + turnover reconstructed from trades on the stitched calendar
        expo = self._exposure(dates_n, trips)
        turn = self._turnover(len(dates_n), len(trips))

        stitched = {
            "n_windows": len(out.folds),
            "n_oos_days": len(dates_n),
            "n_round_trips": len(trips),
            "net_sharpe": M.sharpe(ret_n),
            "gross_sharpe": M.sharpe(ret_g),
            "net_return": M.total_return(eq_n),
            "gross_return": M.total_return(eq_g),
            "sortino": M.sortino(ret_n),
            "profit_factor": M.profit_factor(trips),
            "hit_rate": M.win_rate(trips),
            "max_drawdown": M.max_drawdown(eq_n),
            "gross_max_drawdown": M.max_drawdown(eq_g),
            "final_equity_net": float(eq_n[-1]) if eq_n else None,
            "final_equity_gross": float(eq_g[-1]) if eq_g else None,
            "avg_net_exposure_pct": expo["avg_net_exposure_pct"],
            "avg_gross_exposure_pct": expo["avg_gross_exposure_pct"],
            "avg_daily_turnover": turn["avg_daily_turnover"],
            "annualized_turnover": turn["annualized_turnover"],
            "benchmark_symbol": self.benchmark,
        }
        stitched.update(self._benchmark_block(list(ret_n), dates_n, len(eq_n)))

        # long-only / short-only / combined decomposition (Sharpe + profit factor)
        long_dates, long_eq = _stitch(
            self.capital, [(fr.long_dates, fr.long_equity_net) for fr in out.folds]
        )
        short_dates, short_eq = _stitch(
            self.capital, [(fr.short_dates, fr.short_equity_net) for fr in out.folds]
        )
        long_trips = [t for fr in out.folds for t in fr.long_round_trips]
        short_trips = [t for fr in out.folds for t in fr.short_round_trips]
        out.decomposition = {
            "combined": {
                "net_sharpe": stitched["net_sharpe"],
                "profit_factor": stitched["profit_factor"],
                "n_trades": len(trips),
            },
            "long_only": {
                "net_sharpe": M.sharpe(M.daily_return(long_eq)),
                "profit_factor": M.profit_factor(long_trips),
                "n_trades": len(long_trips),
                "net_return": M.total_return(long_eq),
            },
            "short_only": {
                "net_sharpe": M.sharpe(M.daily_return(short_eq)),
                "profit_factor": M.profit_factor(short_trips),
                "n_trades": len(short_trips),
                "net_return": M.total_return(short_eq),
            },
        }
        out.exposure = {
            "avg_net_exposure_pct": expo["avg_net_exposure_pct"],
            "avg_gross_exposure_pct": expo["avg_gross_exposure_pct"],
            "beta_to_spy": stitched.get("beta"),
        }

        # distribution over per-fold OOS windows (positive = net_return > 0)
        pos = [fr for fr in out.folds if (fr.oos.get("net_return") or 0.0) > 0.0]
        worst = min(
            out.folds,
            key=lambda fr: (
                fr.oos.get("net_return") if fr.oos.get("net_return") is not None else float("inf")
            ),
        )
        n_win = len(out.folds)
        pct_pos = 100.0 * len(pos) / n_win if n_win else None
        out.distribution = {
            "n_windows": n_win,
            "n_positive_windows": len(pos),
            "pct_positive_windows": pct_pos,
            "worst_window": {
                "fold": worst.fold.get("index"),
                "oos_start": worst.fold.get("oos_start"),
                "oos_end": worst.fold.get("oos_end"),
                "params": worst.best_params,
                "net_return": worst.oos.get("net_return"),
                "net_sharpe": worst.oos.get("net_sharpe"),
                "max_drawdown": worst.oos.get("max_drawdown"),
            },
        }
        stitched["pct_positive_windows"] = pct_pos

        out.stitched_dates = dates_n
        out.stitched_equity_gross = eq_g
        out.stitched_equity_net = eq_n
        out.stitched_summary = stitched
        out.param_stability = _param_stability(out.folds)
        out.verdict = evaluate_verdict(stitched, max_dd)

        # ── Task 1: the VALIDATED book's real market exposure (always) ───────
        # Beta + SPY up/down-day split computed on the ACTUAL stitched OOS returns
        # (point-in-time SPY aligned to each stitched date) — resolves whether the
        # reported beta ≈ 0 is real or a construction artifact.
        rn = [float(x) for x in ret_n]
        spy_rets_n = self._spy_returns(dates_n)
        out.market_split = self._market_split(rn, spy_rets_n, dates_n)
        stitched["beta_aligned"] = out.market_split.get("beta")

        # ── Task 2: OPTIONAL SPY hedge (beta-1), same pre-registered verdict ─
        if self.spy_hedge:
            self._apply_hedge(out, max_dd)

    def _exposure(self, dates: list[str], trips: list[dict]) -> dict:
        """Avg NET and GROSS exposure (% of capital) over the stitched OOS days,
        reconstructed from trades: each fixed-notional position adds notional_pct of
        capital of gross, and ±notional_pct of net, on every day it is live."""
        if not dates or self.capital <= 0:
            return {"avg_net_exposure_pct": None, "avg_gross_exposure_pct": None}
        day_dates = dates[1:] if len(dates) > 1 else dates  # drop the capital-seed date
        # Sum each live position's ACTUAL entry notional (÷capital) so a downsized /
        # gross-capped book reports true exposure. Falls back to notional_pct for any
        # trip lacking entry_notional (uncapped run → notional_pct exactly, unchanged).
        cap = self.capital
        gross_frac = 0.0
        net_frac = 0.0
        for d in day_dates:
            for t in trips:
                if t["entry_date"] <= d <= t["exit_date"]:
                    frac = (
                        float(t["entry_notional"]) / cap
                        if t.get("entry_notional") is not None and cap
                        else self.notional_pct
                    )
                    gross_frac += frac
                    net_frac += frac if t["side"] == "long" else -frac
        n = len(day_dates)
        return {
            "avg_gross_exposure_pct": float(gross_frac / n) if n else None,
            "avg_net_exposure_pct": float(net_frac / n) if n else None,
        }

    def _turnover(self, n_days: int, n_trades: int) -> dict:
        """Fixed notional per event, one entry + one exit fill each → traded notional
        = 2·n_trades·notional. Avg daily turnover = that / capital / n_days."""
        if not n_days:
            return {"avg_daily_turnover": None, "annualized_turnover": None}
        avg = 2.0 * n_trades * self.notional_pct / n_days
        return {
            "avg_daily_turnover": float(avg),
            "annualized_turnover": float(avg * M.TRADING_DAYS),
        }

    def _market_split(
        self, book_rets: list[float], spy_rets: list[float], dates: list[str]
    ) -> dict:
        """Aligned beta + SPY up/down-day and up/down-month split of a daily-return
        series. Reuses the Job-3 pure aggregators. `dates` has one more entry than the
        returns (the stitched capital-seed date); dates[1:] labels each return."""
        return {
            "beta": trailing_beta(book_rets, spy_rets),
            "daily": bucket_by_spy_sign(book_rets, spy_rets),
            "monthly": monthly_split(dates[1:], book_rets, spy_rets),
        }

    def _apply_hedge(self, out: PEADWalkForwardResult, max_dd: float) -> None:
        """Overlay a daily beta-1 SPY short (notional = book net exposure) on EACH
        fold's OOS curve, re-stitch, and evaluate against the SAME pre-registered
        thresholds. Additive: only runs when spy_hedge=True. PF is daily-P&L based
        (the overlay is not a round-trip); the unhedged verdict is untouched."""
        segments: list[tuple[list[str], list[float]]] = []
        n_pos = 0
        for fr in out.folds:
            exp_f = net_exposure_series(fr.oos_dates, fr.oos_round_trips)
            spc_f = [self._spy_close(d) for d in fr.oos_dates]
            heq = hedged_equity(fr.oos_dates, fr.oos_equity_net, exp_f, spc_f, self.capital)
            segments.append((fr.oos_dates, heq))
            if heq and (heq[-1] / self.capital - 1.0) > 0.0:
                n_pos += 1

        h_dates, eq_h = _stitch(self.capital, segments)
        if len(eq_h) < 2:
            out.hedged_verdict = evaluate_verdict({}, max_dd)
            return
        ret_h = M.daily_return(eq_h)
        rh = [float(x) for x in ret_h]
        spy_rets_h = self._spy_returns(h_dates)
        n_win = len(out.folds)

        summary = {
            "n_windows": n_win,
            "n_oos_days": len(h_dates),
            "hedge": "beta1_spy_short",
            "net_sharpe": M.sharpe(ret_h),
            "sortino": M.sortino(ret_h),
            "net_return": M.total_return(eq_h),
            "max_drawdown": M.max_drawdown(eq_h),
            "profit_factor": daily_profit_factor(eq_h),  # verdict PF (daily-P&L based)
            "unhedged_daily_profit_factor": daily_profit_factor(out.stitched_equity_net),
            "pct_positive_windows": (100.0 * n_pos / n_win) if n_win else None,
            "final_equity_net": float(eq_h[-1]),
            "beta": trailing_beta(rh, spy_rets_h),  # ≈ 0 if the hedge neutralized it
            "benchmark_symbol": self.benchmark,
            "market_split": {
                "beta": trailing_beta(rh, spy_rets_h),
                "daily": bucket_by_spy_sign(rh, spy_rets_h),
            },
        }
        out.stitched_equity_hedged = eq_h
        out.hedged_summary = summary
        out.hedged_verdict = evaluate_verdict(summary, max_dd)

    def _benchmark_block(self, net_returns: list[float], dates: list[str], n_eq: int) -> dict:
        keys = ("beta", "alpha", "excess_return", "tracking_error", "information_ratio")
        blank = {k: None for k in keys}
        if self.md is None or not net_returns or not dates:
            return blank
        try:
            end_date = date.fromisoformat(dates[-1])
            closes = self.md.get_closes_asof(self.benchmark, end_date, n_eq + 5)
            return benchmark_comparison(net_returns, M.daily_return(closes))
        except Exception as e:  # best-effort; never aborts the verdict
            log.debug("[pead-wf] benchmark unavailable: %s", e)
            return blank


def _param_stability(folds: list[FoldResult]) -> dict:
    """How often each parameter LEVEL was chosen across folds (stability = good;
    thrashing = an overfit search)."""
    out: dict = {}
    for key in ("hold_days", "surprise_threshold"):
        c = Counter(fr.best_params.get(key) for fr in folds)
        out[key] = {str(k): int(v) for k, v in sorted(c.items(), key=lambda kv: str(kv[0]))}
    return out
