"""cashprof/engine.py -- deterministic PIT backtester for the exploratory CbOP study.

Reproduces the FROZEN qualfactor/engine.py accounting (copied, NOT imported; qualfactor
stays byte-identical): trades execute at the close, P&L marks close(t-1)->close(t), a
NaN price yields 0 P&L and the position is carried, NET subtracts fill costs (both sides)
plus daily borrow on short notional, and market beta is book-vs-SPY on IDENTICAL panel rows
(the honest, PIT-correct beta -- never a positionally-zipped de-phased series). The only
strategy-specific input is a score_fn(fund_panel, ticker, as_of_iso) -> float | None; the
book is z-scored cross-sectionally then built dollar- + sector-neutral long-top-quintile /
short-bottom-quintile, and rebalanced on an expanding-window QUARTERLY schedule (one fold
per test quarter, >= 12 training quarters). Dependency-injected (panel / fund_panel /
membership / cost model) so tests run without network. Native floats / None.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from analytics import metrics as M
from backtest.costs import CostModel
from cashprof.folds import build_quarterly_folds
from cashprof.params import (
    BORROW_BPS_HEADLINE,
    GROSS_TARGET,
    MARKET_TICKER,
    MIN_SECTOR_NAMES,
    N_BUCKETS,
    PER_NAME_CAP,
    WINDOW_START,
)
from cashprof.portfolio import cross_sectional_zscore, target_weights, winsorize

log = logging.getLogger(__name__)

MIN_TRAIN_QUARTERS = 12
REBALANCES_PER_YEAR = 4


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _daily_pf(pnl: list[float]) -> float | None:
    wins = sum(p for p in pnl if p > 0.0)
    losses = sum(p for p in pnl if p < 0.0)
    return _f(wins / abs(losses)) if losses != 0.0 else None


def _aligned_beta(book_ret: list[float], mkt_ret: list[float]) -> float | None:
    """Book-vs-market beta on IDENTICAL rows: the SPY return at row i is computed on the
    SAME panel date as the book return at row i, never a de-phased/zipped series."""
    b = np.asarray(book_ret, dtype=float)
    m = np.asarray(mkt_ret, dtype=float)
    ok = np.isfinite(b) & np.isfinite(m)
    if ok.sum() < 20:
        return None
    var = float(np.var(m[ok], ddof=1))
    if var <= 0.0:
        return None
    return _f(float(np.cov(b[ok], m[ok], ddof=1)[0, 1]) / var)


def _compound(returns: list[float]) -> float:
    prod = 1.0
    for r in returns:
        if np.isfinite(r):
            prod *= 1.0 + r
    return float(prod - 1.0)


@dataclass
class CbOPResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    turnover: list[float] = field(default_factory=list)  # one per rebalance
    daily_net_return: list[float] = field(default_factory=list)
    daily_gross_return: list[float] = field(default_factory=list)
    market_return: list[float] = field(default_factory=list)
    folds: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


class CbOPBacktester:
    def __init__(
        self,
        panel,
        sectors: dict,
        fund_panel,
        score_fn,
        *,
        cost_model: CostModel | None = None,
        membership=None,
        market_ticker: str = MARKET_TICKER,
        n_buckets: int = N_BUCKETS,
        sector_neutral: bool = True,
        gross_target: float = GROSS_TARGET,
        per_name_cap: float = PER_NAME_CAP,
        min_sector_names: int = MIN_SECTOR_NAMES,
        borrow_bps: float = BORROW_BPS_HEADLINE,
        initial_capital: float = 100_000.0,
        window_start: str = WINDOW_START,
        min_train_quarters: int = MIN_TRAIN_QUARTERS,
        winsorize_pct: tuple[float, float] | None = None,
    ) -> None:
        if market_ticker not in panel.tickers:
            raise ValueError(f"market ticker {market_ticker!r} must be a panel column")
        self.panel = panel
        self.sectors = dict(sectors)
        self.fund_panel = fund_panel
        self.score_fn = score_fn
        self.cost = cost_model or CostModel()
        self.membership = membership
        self.market_ticker = market_ticker
        self.n_buckets = int(n_buckets)
        self.sector_neutral = bool(sector_neutral)
        self.gross_target = float(gross_target)
        self.per_name_cap = float(per_name_cap)
        self.min_sector_names = int(min_sector_names)
        self.borrow_bps = float(borrow_bps)
        self.capital = float(initial_capital)
        self.min_train_quarters = int(min_train_quarters)
        # None (default) = NO winsorization -> behaviour identical to the phase-2 study. A
        # (lo, hi) tuple clips the cross-section before z-scoring (used by the investment run).
        self.winsorize_pct = winsorize_pct

        self._mkt_col = panel.tickers.index(market_ticker)
        self._uni_tickers = [tk for tk in panel.tickers if tk != market_ticker]
        self.rebalance_rows, self.fold_skeleton = build_quarterly_folds(
            panel.dates, window_start, self.min_train_quarters
        )

    def _scores_at(self, d_iso: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for tk in self._uni_tickers:
            if self.membership is not None and not self.membership.is_member(tk, d_iso):
                continue  # PIT episode gate (blocks post-delisting phantom quarters)
            s = self.score_fn(self.fund_panel, tk, d_iso)
            if s is None:
                continue
            fs = float(s)
            if np.isfinite(fs):
                out[tk] = fs
        return out

    def _weights_at(self, d_iso: str) -> tuple[dict[str, float], int]:
        scores = self._scores_at(d_iso)
        n_eligible = len(scores)
        if not scores:
            return {}, 0
        if self.winsorize_pct is not None:
            scores = winsorize(scores, self.winsorize_pct[0], self.winsorize_pct[1])
        z = cross_sectional_zscore(scores)
        sectors_eff = self.sectors if self.sector_neutral else {tk: "ALL" for tk in z}
        w = target_weights(
            z,
            sectors_eff,
            self.n_buckets,
            gross_target=self.gross_target,
            per_name_cap=self.per_name_cap,
            min_sector_names=self.min_sector_names,
        )
        return w, n_eligible

    def run(self) -> CbOPResult:
        res = CbOPResult()
        if not self.fold_skeleton:
            res.summary = self._summarize(res, 0)
            return res

        p = self.panel.prices
        col = {tk: j for j, tk in enumerate(self.panel.tickers)}
        rebalance_set = {f["rebalance_idx"] for f in self.fold_skeleton}
        fold_by_start = {f["rebalance_idx"]: dict(f) for f in self.fold_skeleton}
        start_idx = self.fold_skeleton[0]["test_start_idx"]
        end_idx = self.fold_skeleton[-1]["test_end_idx"]
        if start_idx < 1:
            raise ValueError("first test quarter must have a prior close to mark against")

        shares: dict[str, float] = {}
        eq_g = eq_n = self.capital
        borrow_daily = self.borrow_bps / 1e4 / float(M.TRADING_DAYS)
        n_rebalances = 0

        for t in range(start_idx, end_idx + 1):
            pnl = 0.0
            for tk, sh in shares.items():
                j = col[tk]
                a, b = p[t - 1, j], p[t, j]
                if np.isfinite(a) and np.isfinite(b):
                    pnl += sh * (b - a)

            cost = 0.0
            traded = 0.0
            if t in rebalance_set:
                d_iso = self.panel.dates[t].isoformat()
                tgt_w, n_eligible = self._weights_at(d_iso)
                new_shares: dict[str, float] = {}
                for tk, w in tgt_w.items():
                    px = p[t, col[tk]]
                    if np.isfinite(px) and px > 0.0:
                        new_shares[tk] = w * self.capital / float(px)
                for tk, sh in shares.items():
                    if tk not in new_shares:
                        px = p[t, col[tk]]
                        if not np.isfinite(px):
                            new_shares[tk] = sh  # cannot trade a NaN-priced name; carry it
                for tk in set(shares) | set(new_shares):
                    px = p[t, col[tk]]
                    if not np.isfinite(px):
                        continue
                    d_sh = new_shares.get(tk, 0.0) - shares.get(tk, 0.0)
                    if d_sh != 0.0:
                        notional = abs(d_sh) * float(px)
                        traded += notional
                        cost += self.cost.fill_cost(notional, d_sh)
                shares = {tk: sh for tk, sh in new_shares.items() if sh != 0.0}
                n_rebalances += 1
                fold = fold_by_start[t]
                fold["n_eligible"] = int(n_eligible)
                fold["n_long"] = int(sum(1 for w in tgt_w.values() if w > 0.0))
                fold["n_short"] = int(sum(1 for w in tgt_w.values() if w < 0.0))
                res.turnover.append(float(traded / self.capital))
                res.folds.append(fold)

            short_notional = 0.0
            for tk, sh in shares.items():
                if sh < 0.0:
                    px = p[t, col[tk]]
                    if np.isfinite(px):
                        short_notional += abs(sh) * float(px)
            borrow = short_notional * borrow_daily

            prev_g, prev_n = eq_g, eq_n
            eq_g += pnl
            eq_n += pnl - cost - borrow
            mkt_a, mkt_b = p[t - 1, self._mkt_col], p[t, self._mkt_col]
            mkt_r = (
                float(mkt_b) / float(mkt_a) - 1.0
                if np.isfinite(mkt_a) and np.isfinite(mkt_b) and mkt_a > 0.0
                else float("nan")
            )
            res.dates.append(self.panel.dates[t].isoformat())
            res.equity_gross.append(float(eq_g))
            res.equity_net.append(float(eq_n))
            res.daily_net_return.append(float(eq_n / prev_n - 1.0) if prev_n > 0.0 else 0.0)
            res.daily_gross_return.append(float(eq_g / prev_g - 1.0) if prev_g > 0.0 else 0.0)
            res.market_return.append(mkt_r)

        self._attach_fold_returns(res)
        res.summary = self._summarize(res, n_rebalances)
        return res

    def _attach_fold_returns(self, res: CbOPResult) -> None:
        """Compounded net + gross return within each fold's test-quarter rows (the walk-
        forward test windows), for %-positive-window and fold reporting."""
        idx_by_date = {d: i for i, d in enumerate(res.dates)}
        for fold in res.folds:
            lo = idx_by_date.get(self.panel.dates[fold["test_start_idx"]].isoformat())
            hi = idx_by_date.get(self.panel.dates[fold["test_end_idx"]].isoformat())
            if lo is None or hi is None:
                fold["net_return"] = None
                continue
            fold["net_return"] = _compound(res.daily_net_return[lo : hi + 1])
            fold["gross_return"] = _compound(res.daily_gross_return[lo : hi + 1])

    def _summarize(self, res: CbOPResult, n_rebalances: int) -> dict:
        net_r = res.daily_net_return
        gross_r = res.daily_gross_return
        daily_pnl = [
            res.equity_net[i] - (res.equity_net[i - 1] if i else self.capital)
            for i in range(len(res.equity_net))
        ]
        fold_returns = [f.get("net_return") for f in res.folds if f.get("net_return") is not None]
        pos = sum(1 for r in fold_returns if r > 0.0)
        avg_turn = _f(np.mean(res.turnover)) if res.turnover else None
        return {
            "n_days": len(res.dates),
            "n_folds": len(res.folds),
            "n_rebalances": int(n_rebalances),
            "net_sharpe": M.sharpe(net_r),
            "gross_sharpe": M.sharpe(gross_r),
            "total_return_net": M.total_return(res.equity_net),
            "total_return_gross": M.total_return(res.equity_gross),
            "max_drawdown": M.max_drawdown(res.equity_net),
            "profit_factor": _daily_pf(daily_pnl),
            "aligned_beta": _aligned_beta(net_r, res.market_return),
            "aligned_abs_beta": (
                abs(_aligned_beta(net_r, res.market_return))
                if _aligned_beta(net_r, res.market_return) is not None
                else None
            ),
            "pct_positive_windows": (
                _f(100.0 * pos / len(fold_returns)) if fold_returns else None
            ),
            "avg_turnover_per_rebalance": avg_turn,
            "annualized_turnover": (
                _f(avg_turn * REBALANCES_PER_YEAR) if avg_turn is not None else None
            ),
            "n_observations": len(net_r),
        }
