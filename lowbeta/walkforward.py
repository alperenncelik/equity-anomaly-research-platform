"""lowbeta/walkforward.py — walk-forward validation of the BAB book with the
PRE-REGISTERED thresholds of lowbeta.params (committed before the first run).

Geometry: rolling IS(252) → embargo(5) → OOS(126), step 126 (statarb
generate_folds with the additive embargo). Per fold, the tiny fixed grid
(beta_window × n_buckets, 4 combos) is swept on IS ONLY; the IS-best combo by
net Sharpe is evaluated once on OOS; OOS net returns are stitched by calendar
date into one curve — the verdict object.

Honesty mechanics carried over from the program:
  * skipped folds are reported, never fabricated;
  * stress columns (borrow 300 bps, slippage 10 bps) RE-USE each fold's chosen
    combo — stress never re-selects parameters;
  * the regime gate runs the FULL-PERIOD book with the PRE-DECLARED
    PRIMARY_COMBO (params.py), not anything a fold chose;
  * the verdict function is pure and testable; a None actual FAILS its check.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np

from analytics import metrics as M
from backtest.costs import CostModel
from lowbeta.engine import LowBetaBacktester, LowBetaResult, _aligned_beta
from lowbeta.params import (
    BEAR_LEG_END,
    BEAR_LEG_START,
    BETA_GATE_ABS,
    BORROW_BPS_HEADLINE,
    BORROW_BPS_STRESS,
    DEFAULT_GRID,
    EMBARGO_DAYS,
    MAX_DD_BOUND,
    PRIMARY_COMBO,
    REGIME_GATE_ALL_WEATHER,
    REGIME_GATE_CONDITIONAL,
    SLIPPAGE_STRESS_BPS,
    STEP_DAYS,
    TEST_DAYS,
    THRESHOLDS,
    TRAIN_DAYS,
)
from statarb.data_panel import Panel
from statarb.walkforward import generate_folds

log = logging.getLogger(__name__)


# ── pre-registered verdict (pure + testable) ──────────────────────────────────


def evaluate_verdict(stats: dict, max_dd: float = MAX_DD_BOUND) -> dict:
    """Stitched-OOS actuals → PASS/FAIL vs the PRE-REGISTERED bars. Includes the
    |aligned beta| gate. None actuals fail."""
    checks: list[dict] = []

    def add(name: str, actual, direction: str, threshold: float) -> None:
        if actual is None:
            passed = False
        elif direction == ">":
            passed = actual > threshold
        elif direction == "<=":
            passed = actual <= threshold
        else:  # "abs<" — |actual| strictly below threshold
            passed = abs(actual) < threshold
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
    add("|aligned beta vs market|", stats.get("aligned_beta"), "abs<", BETA_GATE_ABS)
    return {"checks": checks, "go": all(c["passed"] for c in checks)}


def regime_gate(bear_sharpe: float | None) -> dict:
    """The pre-registered §6/§7-lesson gate on the full-period PRIMARY_COMBO
    book's 2022 bear leg. None (no bear data in window) → 'not-evaluable'."""
    if bear_sharpe is None:
        label = "not-evaluable (window contains no bear-leg days)"
    elif bear_sharpe >= REGIME_GATE_ALL_WEATHER:
        label = "all-weather GO"
    elif bear_sharpe >= REGIME_GATE_CONDITIONAL:
        label = "conditional GO (explicitly NOT all-weather)"
    else:
        label = "NO-GO (regime gate; no salvage per stopping rule)"
    return {
        "bear_leg": [BEAR_LEG_START, BEAR_LEG_END],
        "bear_net_sharpe": bear_sharpe,
        "bounds": {
            "all_weather_min": REGIME_GATE_ALL_WEATHER,
            "conditional_min": REGIME_GATE_CONDITIONAL,
        },
        "label": label,
    }


# ── containers ────────────────────────────────────────────────────────────────


@dataclass
class FoldOut:
    fold: dict
    best_params: dict
    is_metric: float | None
    oos: dict
    oos_dates: list[str] = field(default_factory=list)
    oos_net_return: list[float] = field(default_factory=list)
    oos_gross_return: list[float] = field(default_factory=list)
    oos_market_return: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "fold": self.fold,
            "best_params": self.best_params,
            "is_metric": self.is_metric,
            "oos": self.oos,
        }


@dataclass
class LowBetaWFResult:
    grid: list[dict]
    train_days: int
    test_days: int
    step_days: int
    embargo_days: int
    folds: list[FoldOut] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    stitched_summary: dict = field(default_factory=dict)
    stress: dict = field(default_factory=dict)
    regime: dict = field(default_factory=dict)
    param_stability: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    stitched_dates: list[str] = field(default_factory=list)
    stitched_equity_net: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["folds"] = [f.to_dict() for f in self.folds]
        return d


# ── harness ───────────────────────────────────────────────────────────────────


class LowBetaWalkForward:
    def __init__(
        self,
        panel: Panel,
        sectors: dict[str, str | None],
        cost_model: CostModel | None = None,
        *,
        grid: list[dict] | None = None,
        initial_capital: float = 100_000.0,
        borrow_bps: float = BORROW_BPS_HEADLINE,
    ) -> None:
        self.panel = panel
        self.sectors = dict(sectors)
        self.cost = cost_model or CostModel()
        self.grid = grid if grid is not None else list(DEFAULT_GRID)
        self.capital = float(initial_capital)
        self.borrow_bps = float(borrow_bps)

    def _engine(self, combo: dict, *, cost: CostModel | None = None, borrow=None):
        return LowBetaBacktester(
            self.panel,
            self.sectors,
            cost_model=cost or self.cost,
            beta_window=combo["beta_window"],
            n_buckets=combo["n_buckets"],
            borrow_bps=self.borrow_bps if borrow is None else float(borrow),
            initial_capital=self.capital,
        )

    def _run_block(self, combo: dict, lo: int, hi: int, **kw) -> LowBetaResult:
        return self._engine(combo, **kw).run_rows(lo, hi)

    def run(
        self,
        start,
        train_days: int = TRAIN_DAYS,
        test_days: int = TEST_DAYS,
        step_days: int = STEP_DAYS,
        embargo_days: int = EMBARGO_DAYS,
        max_dd: float = MAX_DD_BOUND,
    ) -> LowBetaWFResult:
        folds, skipped = generate_folds(
            self.panel.dates, start, train_days, test_days, step_days, embargo_days
        )
        out = LowBetaWFResult(
            grid=list(self.grid),
            train_days=train_days,
            test_days=test_days,
            step_days=step_days,
            embargo_days=embargo_days,
            skipped=list(skipped),
        )
        if not folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return out

        for fold in folds:
            # IS sweep — pick by IS net Sharpe (None sorts last; ties → grid order)
            best = None
            for order, combo in enumerate(self.grid):
                is_res = self._run_block(combo, fold.is_start_idx, fold.is_end_idx)
                metric = is_res.summary.get("sharpe")
                sortable = metric if isinstance(metric, (int, float)) else float("-inf")
                cand = (sortable, -order, combo, metric)
                if best is None or cand[:2] > best[:2]:
                    best = cand
            if best is None:
                out.skipped.append({**fold.to_dict(), "reason": "no usable IS objective"})
                continue
            combo, is_metric = best[2], best[3]

            oos = self._run_block(combo, fold.oos_start_idx, fold.oos_end_idx)
            if len(oos.equity_net) < 2:
                out.skipped.append({**fold.to_dict(), "reason": "OOS block has < 2 points"})
                continue

            out.folds.append(
                FoldOut(
                    fold=fold.to_dict(),
                    best_params=dict(combo),
                    is_metric=is_metric,
                    oos={
                        "net_sharpe": oos.summary.get("sharpe"),
                        "net_return": oos.summary.get("total_return"),
                        "profit_factor": oos.summary.get("profit_factor"),
                        "max_drawdown": oos.summary.get("max_drawdown"),
                        "aligned_beta": oos.summary.get("aligned_beta"),
                        "gross_sharpe": (oos.summary.get("gross") or {}).get("sharpe"),
                        "n_days": oos.summary.get("n_days"),
                    },
                    oos_dates=list(oos.dates),
                    oos_net_return=list(oos.daily_net_return),
                    oos_gross_return=[
                        float(x) for x in M.daily_return(oos.equity_gross).tolist()
                    ],
                    oos_market_return=list(oos.market_return),
                )
            )

        self._aggregate(out, max_dd)
        out.stress = self._stress(out)
        out.regime = self._regime(start)
        return out

    # ── aggregate + stitched verdict ─────────────────────────────────────────
    def _aggregate(self, out: LowBetaWFResult, max_dd: float) -> None:
        if not out.folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return
        n_ret: list[float] = []
        mkt_ret: list[float] = []
        dates: list[str] = []
        pnl: list[float] = []
        for fr in out.folds:
            n_ret.extend(fr.oos_net_return)
            mkt_ret.extend(fr.oos_market_return)
            dates.extend(fr.oos_dates)
        eq = [self.capital]
        for r in n_ret:
            eq.append(eq[-1] * (1.0 + r))
            pnl.append(eq[-1] - eq[-2])
        eq = eq[1:]

        pos = sum(1 for fr in out.folds if (fr.oos.get("net_return") or 0.0) > 0.0)
        pct_pos = 100.0 * pos / len(out.folds)
        wins = sum(p for p in pnl if p > 0)
        losses = sum(p for p in pnl if p < 0)
        stitched = {
            "n_windows": len(out.folds),
            "n_oos_days": len(dates),
            "net_sharpe": M.sharpe(n_ret),
            "net_return": M.total_return([self.capital] + eq),
            "max_drawdown": M.max_drawdown([self.capital] + eq),
            "profit_factor": (wins / abs(losses)) if losses else None,
            "pct_positive_windows": pct_pos,
            "aligned_beta": _aligned_beta(n_ret, mkt_ret),
            "sortino": M.sortino(n_ret),
        }
        out.stitched_dates = dates
        out.stitched_equity_net = [float(x) for x in eq]
        out.stitched_summary = stitched
        out.verdict = evaluate_verdict(stitched, max_dd)
        from collections import Counter

        out.param_stability = {
            k: {str(a): int(b) for a, b in sorted(Counter(
                fr.best_params.get(k) for fr in out.folds
            ).items(), key=lambda kv: str(kv[0]))}
            for k in ("beta_window", "n_buckets")
        }

    # ── pre-registered stress columns (SAME combos; never re-selected) ────────
    def _stress(self, out: LowBetaWFResult) -> dict:
        if not out.folds:
            return {}
        scenarios = {
            "borrow_300bps": {"borrow": BORROW_BPS_STRESS, "cost": self.cost},
            "slippage_10bps": {
                "borrow": None,
                "cost": CostModel(
                    commission_per_share=self.cost.commission_per_share,
                    commission_bps=self.cost.commission_bps,
                    slippage_bps=SLIPPAGE_STRESS_BPS,
                    min_commission=self.cost.min_commission,
                ),
            },
        }
        res: dict = {}
        for name, sc in scenarios.items():
            n_ret: list[float] = []
            for fr in out.folds:
                f = fr.fold
                r = self._run_block(
                    fr.best_params,
                    f["oos_start_idx"],
                    f["oos_end_idx"],
                    cost=sc["cost"],
                    borrow=sc["borrow"],
                )
                n_ret.extend(r.daily_net_return)
            res[name] = {"net_sharpe": M.sharpe(n_ret)}
        return res

    # ── full-period regime diagnostic with the PRE-DECLARED primary combo ─────
    def _regime(self, start) -> dict:
        r = self._engine(PRIMARY_COMBO).run(start)
        s = date.fromisoformat(BEAR_LEG_START)
        e = date.fromisoformat(BEAR_LEG_END)
        leg = [
            ret
            for d, ret in zip(r.dates, r.daily_net_return)
            if s <= date.fromisoformat(d) <= e
        ]
        bear_sharpe = M.sharpe(leg) if len(leg) >= 20 else None
        g = regime_gate(bear_sharpe)
        g["primary_combo"] = dict(PRIMARY_COMBO)
        g["full_period_net_sharpe"] = r.summary.get("sharpe")
        g["full_period_aligned_beta"] = r.summary.get("aligned_beta")
        g["n_bear_days"] = len(leg)
        return g
