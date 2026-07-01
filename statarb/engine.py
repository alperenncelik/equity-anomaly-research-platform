"""
statarb/engine.py — portfolio-level backtester for the PCA residual-reversal book.

DISTINCT from the pairs 2-leg engine: this marks an N-name, daily-rebalanced,
dollar-neutral book. Each rebalance date D (using ONLY returns <= D):
  1. pick the eligible cross-section (full lookback window, finite, non-constant);
  2. PCA-residualize (factor_model) and score each residual (sscore);
  3. set dollar-neutral, gross-capped target weights (portfolio);
  4. simulate the rebalance trade cost (backtest/costs CostModel on traded notional
     = turnover × capital) and accrue realized P&L over D → next day.

Reports GROSS and NET equity, turnover, and metrics via analytics/ (reused, never
reimplemented) + benchmark_comparison vs SPY. Native floats / JSON-safe (undefined
→ None). No fabrication: a name without enough history on D is excluded that day;
a held name with no next-day mark contributes 0 (never a guessed price).
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Optional

import numpy as np

from analytics import metrics as M
from analytics.performance import benchmark_comparison
from backtest.costs import CostModel
from statarb.data_panel import Panel
from statarb.factor_model import residualize
from statarb.portfolio import desired_sides, sides_from_weights, target_weights
from statarb.sscore import s_score
from statarb.universe import universe_caveats

log = logging.getLogger(__name__)


@dataclass
class StatArbResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    turnover: list[float] = field(default_factory=list)  # per rebalance (Σ|Δw|)
    round_trips: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    # per-date decision record (s-scores + weights), in-memory only — NOT dumped to
    # JSON (it is large); used for introspection and the no-look-ahead test.
    daily: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("daily", None)
        return d


class StatArbBacktester:
    def __init__(
        self,
        panel: Panel,
        settings,
        cost_model: Optional[CostModel] = None,
        market_data=None,
        benchmark: str = "SPY",
        universe_source: str = "universe",
        lookback: Optional[int] = None,
        n_factors: Optional[int] = None,
        s_open: Optional[float] = None,
        s_close: Optional[float] = None,
        gross_leverage: Optional[float] = None,
    ) -> None:
        self.panel = panel
        self.s = settings
        self.cost = cost_model or CostModel.from_settings(settings)
        self.md = market_data  # only for the SPY benchmark block (optional)
        self.benchmark = benchmark
        self.universe_source = universe_source
        self.lookback = int(settings.statarb_lookback_days if lookback is None else lookback)
        self.n_factors = int(settings.statarb_n_factors if n_factors is None else n_factors)
        self.s_open = float(settings.statarb_s_open if s_open is None else s_open)
        self.s_close = float(settings.statarb_s_close if s_close is None else s_close)
        self.gross = float(
            settings.statarb_gross_leverage if gross_leverage is None else gross_leverage
        )
        self.capital = float(settings.statarb_initial_capital)
        # a day needs at least this many names to fit K factors + leave residuals
        self.min_names = self.n_factors + 2

    # ── per-day eligibility + signals (point-in-time, <= t only) ─────────────
    def _sscores_asof(self, t: int) -> dict[str, Optional[float]]:
        """s-score for every eligible ticker as-of panel row t. Eligible = full,
        finite, non-constant lookback window. Uses ONLY returns <= dates[t]."""
        window = self.panel.window_returns(t, self.lookback)  # (L × N)
        finite = np.all(np.isfinite(window), axis=0)
        nonconst = window.std(axis=0) > 0.0
        eligible = np.where(finite & nonconst)[0]
        if eligible.size < self.min_names:
            return {}

        model = residualize(window[:, eligible], self.n_factors)
        out: dict[str, Optional[float]] = {}
        for local_j, col in enumerate(eligible):
            out[self.panel.tickers[col]] = s_score(model.residuals[:, local_j])
        return out

    def run(self, start) -> StatArbResult:
        start = start if isinstance(start, date) else date.fromisoformat(str(start))
        res = StatArbResult()
        idxs = self.panel.rebalance_indices(start, self.lookback)
        if len(idxs) < 2:
            res.summary = self._summarize(res)
            return res

        col_of = {tk: j for j, tk in enumerate(self.panel.tickers)}
        prev_weights: dict[str, float] = {}
        prev_sides: dict[str, str] = {}
        open_pnl: dict[str, float] = {}  # running gross P&L of each open name-lot

        realized_gross = 0.0  # cumulative gross P&L from completed intervals
        cum_cost = 0.0  # cumulative transaction cost paid to date
        last_k = len(idxs) - 1

        for k, t in enumerate(idxs):
            sscores = self._sscores_asof(t)
            sides = desired_sides(prev_sides, sscores, self.s_open, self.s_close)
            weights = target_weights(sides, self.gross)

            # turnover + rebalance cost (bps on traded notional = Σ|Δw| × capital)
            names = set(weights) | set(prev_weights)
            turnover = float(
                sum(abs(weights.get(tk, 0.0) - prev_weights.get(tk, 0.0)) for tk in names)
            )
            cum_cost += self.cost.fill_cost(turnover * self.capital, 0.0)

            # close/settle name-lots whose side changed (round-trip P&L attribution)
            new_sides = sides_from_weights(weights)
            for tk in list(open_pnl):
                if new_sides.get(tk) != prev_sides.get(tk):
                    self._close_lot(res, tk, prev_sides.get(tk), open_pnl.pop(tk))

            # equity through completed intervals: gross = capital + realized P&L;
            # net additionally carries the costs paid up to and including today.
            res.dates.append(self.panel.dates[t].isoformat())
            res.equity_gross.append(float(self.capital + realized_gross))
            res.equity_net.append(float(self.capital + realized_gross - cum_cost))
            res.turnover.append(turnover)
            res.daily.append(
                {"date": self.panel.dates[t].isoformat(), "sscores": sscores, "weights": weights}
            )

            # accrue P&L over t → t+1 for the weights just set (no look-ahead: the
            # future return is used only for accounting, never for the decision)
            if k < last_k:
                nxt = t + 1
                for tk, w in weights.items():
                    r = self.panel.returns[nxt, col_of[tk]]
                    if not np.isfinite(r):
                        continue  # no mark for this name next day → 0, never guessed
                    pnl = self.capital * w * float(r)
                    realized_gross += pnl
                    open_pnl[tk] = open_pnl.get(tk, 0.0) + pnl

            prev_weights = weights
            prev_sides = new_sides

        # flush any still-open lots at the end (end_of_backtest)
        for tk, pnl in open_pnl.items():
            self._close_lot(res, tk, prev_sides.get(tk), pnl)

        res.summary = self._summarize(res)
        return res

    @staticmethod
    def _close_lot(res: StatArbResult, ticker: str, side: Optional[str], pnl: float) -> None:
        res.round_trips.append(
            {"strategy": "statarb", "ticker": ticker, "side": side, "pnl": float(pnl)}
        )

    # ── metrics (reuse analytics/, never reimplement) ────────────────────────
    def _summarize(self, res: StatArbResult) -> dict:
        eq_net, eq_gross = res.equity_net, res.equity_gross
        ret_net = M.daily_return(eq_net)
        ret_gross = M.daily_return(eq_gross)
        # Gross and net both start at `capital`, so their final gap is exactly the
        # accumulated transaction cost.
        total_cost = float(eq_gross[-1] - eq_net[-1]) if eq_net and eq_gross else 0.0
        avg_turnover = float(np.mean(res.turnover)) if res.turnover else None

        summary = {
            "n_days": int(len(res.dates)),
            "n_round_trips": int(len(res.round_trips)),
            "initial_capital": float(self.capital),
            "final_equity_net": float(eq_net[-1]) if eq_net else None,
            "final_equity_gross": float(eq_gross[-1]) if eq_gross else None,
            "total_costs": total_cost,
            "avg_daily_turnover": avg_turnover,
            "annualized_turnover": (
                (avg_turnover * M.TRADING_DAYS) if avg_turnover is not None else None
            ),
            # headline = NET of costs
            "total_return": M.total_return(eq_net),
            "volatility": M.volatility(ret_net),
            "sharpe": M.sharpe(ret_net),
            "sortino": M.sortino(ret_net),
            "max_drawdown": M.max_drawdown(eq_net),
            "calmar": M.calmar(ret_net, eq_net),
            "win_rate": M.win_rate(res.round_trips),
            "profit_factor": M.profit_factor(res.round_trips),
            "gross": {
                "total_return": M.total_return(eq_gross),
                "sharpe": M.sharpe(ret_gross),
                "max_drawdown": M.max_drawdown(eq_gross),
            },
            "benchmark_symbol": self.benchmark,
            "n_universe": int(self.panel.n_tickers),
            "n_dropped": int(len(self.panel.dropped)),
            "config": {
                "lookback_days": self.lookback,
                "n_factors": self.n_factors,
                "s_open": self.s_open,
                "s_close": self.s_close,
                "gross_leverage": self.gross,
            },
            "notes": universe_caveats(self.panel.n_tickers, self.universe_source)
            + [
                "Headline metrics are NET of transaction costs; gross alongside.",
                "PHASE 0 sizing: equal-weight, dollar-neutral, gross-capped — no optimizer.",
                "Costs: slippage+commission bps on traded notional (turnover × capital); "
                "per-share commission not modeled at portfolio level.",
                "A day with names on only one side is held FLAT (a dollar-neutral book "
                "can't be one-sided); round-trip P&L is gross of costs.",
            ],
        }

        bench = {
            k: None
            for k in ("beta", "alpha", "excess_return", "tracking_error", "information_ratio")
        }
        try:
            if self.md is not None and np.asarray(ret_net).size and res.dates:
                end_date = date.fromisoformat(res.dates[-1])
                closes = self.md.get_closes_asof(self.benchmark, end_date, len(eq_net) + 5)
                bench = benchmark_comparison(ret_net, M.daily_return(closes))
        except Exception as e:
            log.debug("[statarb] benchmark unavailable: %s", e)
        summary.update(bench)
        return summary
