"""lowvol/walkforward.py -- walk-forward validation of the C1 / H1b low-volatility book with
the PRE-REGISTERED bars of lowvol.params (committed BEFORE the first run, ledger #10 / N=10).

Geometry: rolling IS(252) -> embargo(5) -> OOS(126), step 126 (statarb generate_folds). Per
fold the fixed 4-combo grid (vol window x bucket width) is swept on IS ONLY; the IS-best combo
by net Sharpe is evaluated once on OOS; OOS net returns are stitched into one curve -> verdict.

Mirrors resmom/walkforward.py. Differences: no residualize plumbing / momentum tripwire; the
diagnostics are (a) idiosyncratic-vol sort, (b) no-sector-neutral, (c) the section-8 BETA-SCALED
comparison -- all at PRIMARY_COMBO, REPORTED, never selected on. The regime gate (SPY<200dMA +
calendar legs) and the DSR gate are computed by the driver on the stitched series.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field

from analytics import metrics as M
from backtest.costs import CostModel
from lowvol.engine import LowVolBacktester, LowVolResult, _aligned_beta
from lowvol.params import (
    BETA_GATE_ABS,
    BORROW_BPS_HEADLINE,
    BORROW_BPS_STRESS,
    DEFAULT_GRID,
    EMBARGO_DAYS,
    MAX_DD_BOUND,
    PRIMARY_COMBO,
    SLIPPAGE_STRESS_BPS,
    STEP_DAYS,
    TEST_DAYS,
    THRESHOLDS,
    TRAIN_DAYS,
)
from statarb.data_panel import Panel
from statarb.walkforward import generate_folds

log = logging.getLogger(__name__)


def worst_calendar_month(dates: list[str], daily_returns: list[float]) -> float | None:
    if not dates or len(dates) != len(daily_returns):
        return None
    by_month: dict[str, float] = {}
    for d, r in zip(dates, daily_returns):
        key = str(d)[:7]
        by_month[key] = by_month.get(key, 1.0) * (1.0 + float(r))
    return float(min(v - 1.0 for v in by_month.values())) if by_month else None


def beta_sign_constant(betas: list[float | None]) -> bool:
    vals = [b for b in betas if isinstance(b, (int, float)) and b != 0.0]
    if len(vals) < 2:
        return False
    return all(b > 0 for b in vals) or all(b < 0 for b in vals)


def evaluate_verdict(stats: dict, max_dd: float = MAX_DD_BOUND) -> dict:
    """Stitched-OOS actuals -> PASS/FAIL vs the 5 PRE-REGISTERED bars. None actuals fail. The
    DSR >= 0.95 requirement is a SEPARATE gate applied by the driver at N=10."""
    checks: list[dict] = []

    def add(name: str, actual, direction: str, threshold: float) -> None:
        if actual is None:
            passed = False
        elif direction == ">":
            passed = actual > threshold
        elif direction == "<=":
            passed = actual <= threshold
        else:  # "abs<"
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
class LowVolWFResult:
    grid: list[dict]
    train_days: int
    test_days: int
    step_days: int
    embargo_days: int
    folds: list[FoldOut] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    stitched_summary: dict = field(default_factory=dict)
    stress: dict = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)
    param_stability: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    stitched_dates: list[str] = field(default_factory=list)
    stitched_equity_net: list[float] = field(default_factory=list)
    stitched_net_return: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["folds"] = [f.to_dict() for f in self.folds]
        return d


class LowVolWalkForward:
    def __init__(
        self,
        panel: Panel,
        sectors: dict[str, str | None],
        cost_model: CostModel | None = None,
        *,
        grid: list[dict] | None = None,
        membership=None,
        initial_capital: float = 100_000.0,
        borrow_bps: float = BORROW_BPS_HEADLINE,
    ) -> None:
        self.panel = panel
        self.sectors = dict(sectors)
        self.cost = cost_model or CostModel()
        self.grid = grid if grid is not None else list(DEFAULT_GRID)
        self.membership = membership
        self.capital = float(initial_capital)
        self.borrow_bps = float(borrow_bps)

    def _engine(
        self,
        combo: dict,
        *,
        cost=None,
        borrow=None,
        sort_variable="total",
        sector_neutral=True,
        beta_scaled=False,
    ):
        return LowVolBacktester(
            self.panel,
            self.sectors,
            cost_model=cost or self.cost,
            vol_window=combo["vol_window"],
            n_buckets=combo["n_buckets"],
            sort_variable=sort_variable,
            sector_neutral=sector_neutral,
            beta_scaled=beta_scaled,
            membership=self.membership,
            borrow_bps=self.borrow_bps if borrow is None else float(borrow),
            initial_capital=self.capital,
        )

    def _run_block(self, combo: dict, lo: int, hi: int, **kw) -> LowVolResult:
        return self._engine(combo, **kw).run_rows(lo, hi)

    def run(
        self,
        start,
        train_days=TRAIN_DAYS,
        test_days=TEST_DAYS,
        step_days=STEP_DAYS,
        embargo_days=EMBARGO_DAYS,
        max_dd=MAX_DD_BOUND,
    ) -> LowVolWFResult:
        folds, skipped = generate_folds(
            self.panel.dates, start, train_days, test_days, step_days, embargo_days
        )
        out = LowVolWFResult(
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
                    oos_gross_return=[float(x) for x in M.daily_return(oos.equity_gross).tolist()],
                    oos_market_return=list(oos.market_return),
                )
            )

        self._aggregate(out, max_dd)
        out.stress = self._stress(out)
        out.diagnostics = self._diagnostics(out)
        return out

    def _aggregate(self, out: LowVolWFResult, max_dd: float) -> None:
        if not out.folds:
            out.verdict = evaluate_verdict({}, max_dd)
            return
        n_ret: list[float] = []
        mkt_ret: list[float] = []
        dates: list[str] = []
        for fr in out.folds:
            n_ret.extend(fr.oos_net_return)
            mkt_ret.extend(fr.oos_market_return)
            dates.extend(fr.oos_dates)
        eq = [self.capital]
        pnl: list[float] = []
        for r in n_ret:
            eq.append(eq[-1] * (1.0 + r))
            pnl.append(eq[-1] - eq[-2])
        eq = eq[1:]
        pos = sum(1 for fr in out.folds if (fr.oos.get("net_return") or 0.0) > 0.0)
        wins = sum(p for p in pnl if p > 0)
        losses = sum(p for p in pnl if p < 0)
        stitched = {
            "n_windows": len(out.folds),
            "n_oos_days": len(dates),
            "net_sharpe": M.sharpe(n_ret),
            "net_return": M.total_return([self.capital] + eq),
            "max_drawdown": M.max_drawdown([self.capital] + eq),
            "profit_factor": (wins / abs(losses)) if losses else None,
            "pct_positive_windows": 100.0 * pos / len(out.folds),
            "aligned_beta": _aligned_beta(n_ret, mkt_ret),
            "sortino": M.sortino(n_ret),
            "worst_oos_month_return": worst_calendar_month(
                dates, n_ret
            ),  # informational (not a bar)
        }
        out.stitched_dates = dates
        out.stitched_equity_net = [float(x) for x in eq]
        out.stitched_net_return = [float(x) for x in n_ret]
        out.stitched_summary = stitched
        out.verdict = evaluate_verdict(stitched, max_dd)
        out.param_stability = {
            k: {
                str(a): int(b)
                for a, b in sorted(
                    Counter(fr.best_params.get(k) for fr in out.folds).items(),
                    key=lambda kv: str(kv[0]),
                )
            }
            for k in ("vol_window", "n_buckets")
        }

    def _stress(self, out: LowVolWFResult) -> dict:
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

    def _diagnostics(self, out: LowVolWFResult) -> dict:
        if not out.folds:
            return {}

        def variant(**kw) -> dict:
            n_ret: list[float] = []
            mkt: list[float] = []
            for fr in out.folds:
                f = fr.fold
                r = self._run_block(PRIMARY_COMBO, f["oos_start_idx"], f["oos_end_idx"], **kw)
                n_ret.extend(r.daily_net_return)
                mkt.extend(r.market_return)
            eq = [self.capital]
            for x in n_ret:
                eq.append(eq[-1] * (1.0 + x))
            return {
                "net_sharpe": M.sharpe(n_ret),
                "net_return": M.total_return(eq),
                "aligned_beta": _aligned_beta(n_ret, mkt),
            }

        per_fold_beta = [
            {"fold": fr.fold["index"], "aligned_beta": fr.oos.get("aligned_beta")}
            for fr in out.folds
        ]
        return {
            "primary_combo": dict(PRIMARY_COMBO),
            "headline_net_sharpe": out.stitched_summary.get("net_sharpe"),
            "idio_vol_sort": variant(sort_variable="idio"),
            "no_sector_neutral": variant(sector_neutral=False),
            "beta_scaled_section8": variant(beta_scaled=True),
            "per_fold_aligned_beta": per_fold_beta,
            "beta_sign_constant": beta_sign_constant([r["aligned_beta"] for r in per_fold_beta]),
            "note": "diagnostics are REPORTED, never selected on (pre-registered)",
        }
