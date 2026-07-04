"""
statarb/walkforward.py — OFFLINE, dev-only WALK-FORWARD validation for the statarb
(PCA residual-reversal) engine, with PRE-REGISTERED pass/fail thresholds.

Additive: it REUSES StatArbBacktester unchanged (a thin subclass overrides only the
signal lookup so precomputed s-scores can be replayed — the P&L/cost/turnover/metric
code is the real engine) and never touches live trading; the scheduler never imports
it.

Why
---
A single in-sample backtest of a parameter sweep proves nothing — some combo always
looks good on the data it was tuned to. The honest test: choose params on an IS
window ONLY, then judge them on the immediately-following OOS window they never saw;
roll that forward and stitch the OOS segments into one out-of-sample curve. The
stitched OOS aggregate — checked against thresholds fixed BEFORE the run — is the
verdict. The per-fold IS-vs-OOS gap is the overfitting signal.

Performance
-----------
The expensive per-day work is the PCA residualization + OU s-score fit, which depend
ONLY on (lookback, n_factors) — NOT on the s_open/s_close thresholds. So we compute
the s-score panel ONCE per (lookback, n_factors) over the whole range (keyed by the
absolute panel row index, which is invariant to where a window ends), then sweep
s_open/s_close as a cheap portfolio + fill replay on top. With lookback fixed and
n_factors ∈ {10, 15}, that is just TWO PCA passes for the entire grid search.

No fabrication: a fold whose OOS window runs past the data is SKIPPED and reported.
Native floats / JSON-safe (undefined → None).
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Callable, Optional

import numpy as np

from analytics import metrics as M
from analytics.performance import benchmark_comparison
from backtest.costs import CostModel
from statarb.data_panel import Panel
from statarb.engine import StatArbBacktester

log = logging.getLogger(__name__)

# Small, FIXED grid — deliberately tiny to avoid overfitting the search itself and
# to keep the PCA compute bounded (lookback fixed → only 2 distinct PCA passes).
DEFAULT_GRID: list[dict] = [
    {"lookback": lb, "n_factors": nf, "s_open": so, "s_close": sc}
    for lb in (252,)
    for nf in (10, 15)
    for so in (1.25, 2.0)
    for sc in (0.5, 0.75)
]

# ── PRE-REGISTERED verdict thresholds (fixed before any run; do not move) ──────
# (direction, threshold). ">" = actual must exceed; "<=" = actual must be at most.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "gross_sharpe": (">", 0.5),
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
DEFAULT_MAX_DD = 0.15  # max-drawdown bound (magnitude); overridable via --max-dd


def is_net_sharpe(summary: dict) -> Optional[float]:
    """Default objective: a fold's IS NET Sharpe (after costs). Higher is better;
    None (undefined on too-short history) sorts last in the grid search."""
    return summary.get("sharpe")


def is_net_return(summary: dict) -> Optional[float]:
    return summary.get("total_return")


OBJECTIVES: dict[str, Callable[[dict], Optional[float]]] = {
    "net_sharpe": is_net_sharpe,
    "net_return": is_net_return,
}


# ── fold geometry (day / panel-row based) ─────────────────────────────────────


@dataclass(frozen=True)
class Fold:
    """One IS→OOS split over the panel's business-day rows. Bounds are INCLUSIVE
    row indices; the OOS block is strictly AFTER the IS block (oos_start_idx =
    is_end_idx + 1) and consecutive folds' OOS blocks are contiguous + disjoint."""

    index: int
    is_start_idx: int
    is_end_idx: int
    oos_start_idx: int
    oos_end_idx: int
    is_start: str
    is_end: str
    oos_start: str
    oos_end: str

    def to_dict(self) -> dict:
        return asdict(self)


def generate_folds(
    dates: list,
    start,
    train_days: int = 252,
    test_days: int = 63,
    step_days: int = 63,
    embargo_days: int = 0,
) -> tuple[list[Fold], list[dict]]:
    """Roll rolling train/test folds across the panel `dates` (a list of dates),
    anchored at the first row on/after `start`. Returns (folds, skipped). A fold
    whose OOS block would run past the last available row is NOT fabricated — it is
    dropped and reported in `skipped` (and, since OOS end grows monotonically, ends
    the roll).

    `embargo_days` (ADDITIVE, default 0 = exact historical behavior) inserts a gap
    of that many rows between the IS end and the OOS start, so information from
    positions straddling the boundary cannot bleed IS→OOS. With embargo E > 0 the
    embargoed rows belong to NEITHER block (they are skipped, not fabricated)."""
    start = start if isinstance(start, date) else date.fromisoformat(str(start))
    n = len(dates)
    folds: list[Fold] = []
    skipped: list[dict] = []

    i0 = next((i for i, d in enumerate(dates) if d >= start), None)
    if i0 is None:
        return folds, [{"reason": f"no panel dates on/after start {start.isoformat()}"}]

    embargo = max(0, int(embargo_days))
    f = 0
    while True:
        is_start_idx = i0 + f * step_days
        is_end_idx = is_start_idx + train_days - 1
        oos_start_idx = is_end_idx + 1 + embargo
        oos_end_idx = oos_start_idx + test_days - 1

        if is_start_idx > n - 1:  # nothing left to start an IS window
            break
        if oos_end_idx > n - 1:
            # Too-short tail fold: the OOS block needs rows past the data end.
            skipped.append(
                {
                    "index": len(folds),
                    "is_start_idx": is_start_idx,
                    "oos_start_idx": oos_start_idx,
                    "oos_end_idx": oos_end_idx,
                    "reason": (
                        f"OOS block needs row {oos_end_idx} but only {n} rows exist "
                        "— skipped, not fabricated"
                    ),
                }
            )
            break

        folds.append(
            Fold(
                index=len(folds),
                is_start_idx=is_start_idx,
                is_end_idx=is_end_idx,
                oos_start_idx=oos_start_idx,
                oos_end_idx=oos_end_idx,
                is_start=dates[is_start_idx].isoformat(),
                is_end=dates[is_end_idx].isoformat(),
                oos_start=dates[oos_start_idx].isoformat(),
                oos_end=dates[oos_end_idx].isoformat(),
            )
        )
        f += 1

    return folds, skipped


# ── engine reuse: replay precomputed s-scores through the real engine ─────────


class _CachedStatArb(StatArbBacktester):
    """StatArbBacktester that reads s-scores from a PRECOMPUTED cache (keyed by the
    absolute panel row index) instead of recomputing the PCA/OU each call. Only the
    signal lookup is overridden — sizing, P&L, costs, turnover and metrics are the
    unchanged engine, so a replay is identical to a fresh run but skips the PCA."""

    def __init__(self, *args, signal_cache: Optional[dict] = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._cache = signal_cache or {}

    def _sscores_asof(self, t: int) -> dict:
        return self._cache.get(t, {})


def _slice_panel(panel: Panel, end_idx: int) -> Panel:
    """A view of `panel` keeping rows [0 .. end_idx] — absolute row indices are
    preserved, so a signal cache keyed by absolute index still matches. Keeping row
    0 retains the pre-window history the lookback needs (no look-ahead)."""
    return Panel(
        dates=panel.dates[: end_idx + 1],
        tickers=panel.tickers,
        prices=panel.prices[: end_idx + 1],
        returns=panel.returns[: end_idx + 1],
        dropped=panel.dropped,
    )


# ── result containers ────────────────────────────────────────────────────────


@dataclass
class FoldResult:
    fold: dict
    best_params: dict
    is_metric: Optional[float]  # IS objective value of the chosen combo
    oos: dict  # compact OOS metrics (gross/net Sharpe, returns, PF, turnover, ...)
    # in-memory OOS series (for stitching + tests); omitted from to_dict()
    oos_dates: list[str] = field(default_factory=list)
    oos_equity_gross: list[float] = field(default_factory=list)
    oos_equity_net: list[float] = field(default_factory=list)
    oos_turnover: list[float] = field(default_factory=list)
    oos_round_trips: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "fold": self.fold,
            "best_params": self.best_params,
            "is_metric": self.is_metric,
            "oos": self.oos,
        }


@dataclass
class WalkForwardResult:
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
    distribution: dict = field(default_factory=dict)
    param_stability: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["folds"] = [fr.to_dict() for fr in self.folds]
        return d


def _oos_metrics(summary: dict) -> dict:
    """Extract the per-fold OOS metric line from an engine summary."""
    g = summary.get("gross") or {}
    return {
        "gross_sharpe": g.get("sharpe"),
        "net_sharpe": summary.get("sharpe"),
        "gross_return": g.get("total_return"),
        "net_return": summary.get("total_return"),
        "profit_factor": summary.get("profit_factor"),
        "hit_rate": summary.get("win_rate"),
        "avg_turnover": summary.get("avg_daily_turnover"),
        "annualized_turnover": summary.get("annualized_turnover"),
        "max_drawdown": summary.get("max_drawdown"),
        "n_days": summary.get("n_days"),
    }


# ── the pre-registered verdict (pure + testable) ──────────────────────────────


def evaluate_verdict(stats: dict, max_dd: float = DEFAULT_MAX_DD) -> dict:
    """Map stitched-OOS actuals to PASS/FAIL against the PRE-REGISTERED thresholds
    and an overall GO/NO-GO. Pure — no goalpost moving: thresholds come from the
    module-level constants (+ the max_dd bound). A None actual FAILS its check."""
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

    add("OOS gross Sharpe", stats.get("gross_sharpe"), *THRESHOLDS["gross_sharpe"])
    add("OOS net Sharpe", stats.get("net_sharpe"), *THRESHOLDS["net_sharpe"])
    add("OOS profit factor", stats.get("profit_factor"), *THRESHOLDS["profit_factor"])
    add(
        "Positive OOS windows %",
        stats.get("pct_positive_windows"),
        *THRESHOLDS["pct_positive_windows"],
    )
    add("Max drawdown (net)", stats.get("max_drawdown"), "<=", max_dd)

    return {"checks": checks, "go": all(c["passed"] for c in checks)}


# ── harness ──────────────────────────────────────────────────────────────────


class StatArbWalkForward:
    def __init__(
        self,
        panel: Panel,
        settings,
        cost_model: Optional[CostModel] = None,
        market_data=None,
        benchmark: str = "SPY",
        *,
        grid: Optional[list[dict]] = None,
        objective: Optional[Callable[[dict], Optional[float]]] = None,
        objective_name: str = "net_sharpe",
        gross_leverage: Optional[float] = None,
    ) -> None:
        self.panel = panel
        self.s = settings
        self.cost = cost_model or CostModel.from_settings(settings)
        self.md = market_data  # only for the SPY benchmark on the stitched curve
        self.benchmark = benchmark
        self.grid = grid if grid is not None else DEFAULT_GRID
        self.objective = objective or OBJECTIVES.get(objective_name, is_net_sharpe)
        self.objective_name = objective_name
        self.gross = float(
            settings.statarb_gross_leverage if gross_leverage is None else gross_leverage
        )
        self.capital = float(settings.statarb_initial_capital)

    # ── precompute the s-score panel ONCE per (lookback, n_factors) ──────────
    def _signal_cache(self, lookback: int, n_factors: int, lo: int, hi: int) -> dict:
        eng = StatArbBacktester(
            self.panel,
            self.s,
            market_data=None,
            lookback=lookback,
            n_factors=n_factors,
            gross_leverage=self.gross,
        )
        cache: dict = {}
        for t in range(max(lookback, lo), hi + 1):
            cache[t] = eng._sscores_asof(t)
        return cache

    def _run_window(self, combo: dict, cache: dict, start_idx: int, end_idx: int, market_data=None):
        """Replay one grid combo over the inclusive row block [start_idx, end_idx]
        using the precomputed s-scores (cheap: no PCA)."""
        sub = _slice_panel(self.panel, end_idx)
        eng = _CachedStatArb(
            sub,
            self.s,
            cost_model=self.cost,
            market_data=market_data,
            benchmark=self.benchmark,
            lookback=combo["lookback"],
            n_factors=combo["n_factors"],
            s_open=combo["s_open"],
            s_close=combo["s_close"],
            gross_leverage=self.gross,
            signal_cache=cache,
        )
        return eng.run(self.panel.dates[start_idx])

    def _select_is_best(self, fold: Fold, caches: dict):
        """Sweep the grid over the IS block; return (best_combo, IS objective).
        None objectives sort last; ties break by grid order (stable)."""
        best = None  # (sortable, -order, combo, raw_metric)
        for order, combo in enumerate(self.grid):
            cache = caches[(combo["lookback"], combo["n_factors"])]
            res = self._run_window(combo, cache, fold.is_start_idx, fold.is_end_idx)
            metric = self.objective(res.summary)
            sortable = metric if isinstance(metric, (int, float)) else float("-inf")
            cand = (sortable, -order, combo, metric)
            if best is None or cand[:2] > best[:2]:
                best = cand
        if best is None:
            return None, None
        return best[2], best[3]

    def run(
        self,
        start,
        train_days: int = 252,
        test_days: int = 63,
        step_days: int = 63,
        max_dd: float = DEFAULT_MAX_DD,
    ) -> WalkForwardResult:
        folds, skipped = generate_folds(self.panel.dates, start, train_days, test_days, step_days)
        out = WalkForwardResult(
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

        # Precompute s-scores once per distinct (lookback, n_factors) over the span
        # of rows any fold will touch.
        lo = folds[0].is_start_idx
        hi = folds[-1].oos_end_idx
        caches: dict = {}
        for combo in self.grid:
            key = (combo["lookback"], combo["n_factors"])
            if key not in caches:
                caches[key] = self._signal_cache(key[0], key[1], lo, hi)

        for fold in folds:
            best_combo, is_metric = self._select_is_best(fold, caches)
            if best_combo is None:
                out.skipped.append(
                    {**fold.to_dict(), "reason": "no usable IS objective for any grid combo"}
                )
                continue

            # Evaluate ONLY the IS-best combo out-of-sample (the honest test).
            cache = caches[(best_combo["lookback"], best_combo["n_factors"])]
            oos = self._run_window(best_combo, cache, fold.oos_start_idx, fold.oos_end_idx)
            if len(oos.equity_net) < 2:
                out.skipped.append({**fold.to_dict(), "reason": "OOS block has < 2 equity points"})
                continue

            out.folds.append(
                FoldResult(
                    fold=fold.to_dict(),
                    best_params=dict(best_combo),
                    is_metric=is_metric,
                    oos=_oos_metrics(oos.summary),
                    oos_dates=list(oos.dates),
                    oos_equity_gross=list(oos.equity_gross),
                    oos_equity_net=list(oos.equity_net),
                    oos_turnover=list(oos.turnover),
                    oos_round_trips=list(oos.round_trips),
                )
            )

        self._aggregate(out, max_dd)
        return out

    # ── stitch OOS segments → aggregate → distribution → verdict ─────────────
    def _aggregate(self, out: WalkForwardResult, max_dd: float) -> None:
        if not out.folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return

        g_ret: list[float] = []
        n_ret: list[float] = []
        trips: list[dict] = []
        turns: list[float] = []
        ret_dates: list[str] = []
        for fr in out.folds:
            gr = M.daily_return(fr.oos_equity_gross)
            nr = M.daily_return(fr.oos_equity_net)
            g_ret.extend(float(x) for x in gr.tolist())
            n_ret.extend(float(x) for x in nr.tolist())
            trips.extend(fr.oos_round_trips)
            turns.extend(fr.oos_turnover)
            ret_dates.extend(fr.oos_dates[1:])

        eq_g = _recompound(self.capital, g_ret)
        eq_n = _recompound(self.capital, n_ret)
        dates = [out.folds[0].oos_dates[0]] + ret_dates

        avg_turn = float(np.mean(turns)) if turns else None
        stitched = {
            "n_windows": len(out.folds),
            "n_oos_days": len(dates),
            "n_round_trips": len(trips),
            "gross_sharpe": M.sharpe(g_ret),
            "net_sharpe": M.sharpe(n_ret),
            "gross_return": M.total_return(eq_g),
            "net_return": M.total_return(eq_n),
            "sortino": M.sortino(n_ret),
            "profit_factor": M.profit_factor(trips),
            "hit_rate": M.win_rate(trips),
            "max_drawdown": M.max_drawdown(eq_n),
            "gross_max_drawdown": M.max_drawdown(eq_g),
            "avg_daily_turnover": avg_turn,
            "annualized_turnover": (avg_turn * M.TRADING_DAYS) if avg_turn is not None else None,
            "final_equity_net": float(eq_n[-1]) if eq_n else None,
            "final_equity_gross": float(eq_g[-1]) if eq_g else None,
            "benchmark_symbol": self.benchmark,
        }
        stitched.update(self._benchmark_block(n_ret, dates, len(eq_n)))

        # distribution stats over per-fold OOS windows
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

        out.stitched_dates = dates
        out.stitched_equity_gross = eq_g
        out.stitched_equity_net = eq_n
        out.stitched_summary = stitched
        out.param_stability = _param_stability(out.folds)
        out.verdict = evaluate_verdict(stitched, max_dd)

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
            log.debug("[statarb-wf] benchmark unavailable: %s", e)
            return blank


def _recompound(capital: float, returns: list[float]) -> list[float]:
    eq = [float(capital)]
    for r in returns:
        eq.append(float(eq[-1] * (1.0 + r)))
    return eq


def _param_stability(folds: list[FoldResult]) -> dict:
    """How often each parameter LEVEL was chosen across folds (stability = a good
    sign; thrashing params = an overfit search)."""
    out: dict = {}
    for key in ("lookback", "n_factors", "s_open", "s_close"):
        c = Counter(fr.best_params.get(key) for fr in folds)
        out[key] = {str(k): int(v) for k, v in sorted(c.items(), key=lambda kv: str(kv[0]))}
    return out
