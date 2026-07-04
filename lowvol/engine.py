"""lowvol/engine.py -- deterministic, point-in-time backtester for the C1 / H1b defensive
low-VOLATILITY book. Mirrors resmom/engine.py (same rebalance/marking/borrow accounting and
summary), swapping residual momentum for a realized-vol sort and adding:

  * a PIT-membership GATE -- at each rebalance a name is rankable iff it is in the effective
    quarterly snapshot for that date (pituniverse/membership.py; no look-ahead);
  * reported-only construction flags: sort_variable in {"total","idio"}, sector_neutral,
    beta_scaled (the section-8 comparison).

Trades execute at t's close; P&L marks yesterday's book close(t-1)->close(t). NaN price -> 0
P&L, position carried, never guessed. NET subtracts fill costs (both sides) + daily borrow on
short notional. Aligned beta is book-vs-SPY on identical panel rows. Native floats / None.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from analytics import metrics as M
from backtest.costs import CostModel
from lowvol.params import (
    BORROW_BPS_HEADLINE,
    GROSS_TARGET,
    MARKET_TICKER,
    PER_NAME_CAP,
    REBALANCE_DAYS,
)
from lowvol.portfolio import target_weights
from lowvol.signal import idiosyncratic_vol_scores, realized_vol_scores, shrunk_betas
from statarb.data_panel import Panel

log = logging.getLogger(__name__)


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


def _daily_hit(pnl: list[float]) -> float | None:
    nz = [p for p in pnl if p != 0.0]
    return _f(sum(1 for p in nz if p > 0.0) / len(nz)) if nz else None


def _aligned_beta(book_ret: list[float], mkt_ret: list[float]) -> float | None:
    b = np.asarray(book_ret, dtype=float)
    m = np.asarray(mkt_ret, dtype=float)
    ok = np.isfinite(b) & np.isfinite(m)
    if ok.sum() < 20:
        return None
    var = float(np.var(m[ok], ddof=1))
    if var <= 0.0:
        return None
    return _f(float(np.cov(b[ok], m[ok], ddof=1)[0, 1]) / var)


@dataclass
class LowVolResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    turnover: list[float] = field(default_factory=list)
    daily_net_return: list[float] = field(default_factory=list)
    market_return: list[float] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


class LowVolBacktester:
    def __init__(
        self,
        panel: Panel,
        sectors: dict[str, str | None],
        cost_model: CostModel | None = None,
        *,
        vol_window: int = 252,
        n_buckets: int = 5,
        sort_variable: str = "total",  # "total" (headline) | "idio" (diagnostic)
        sector_neutral: bool = True,  # False = no-sector diagnostic
        beta_scaled: bool = False,  # True = section-8 beta-scaled diagnostic
        beta_shrink: float = 0.6,
        membership=None,  # pituniverse.membership.ArmMembership or None (no gate, for tests)
        market_ticker: str = MARKET_TICKER,
        rebalance_days: int = REBALANCE_DAYS,
        borrow_bps: float = BORROW_BPS_HEADLINE,
        gross_target: float = GROSS_TARGET,
        per_name_cap: float = PER_NAME_CAP,
        initial_capital: float = 100_000.0,
    ) -> None:
        if market_ticker not in panel.tickers:
            raise ValueError(f"market ticker {market_ticker!r} must be a panel column")
        if sort_variable not in ("total", "idio"):
            raise ValueError("sort_variable must be 'total' or 'idio'")
        self.panel = panel
        self.sectors = dict(sectors)
        self.cost = cost_model or CostModel()
        self.vol_window = int(vol_window)
        self.n_buckets = int(n_buckets)
        self.sort_variable = sort_variable
        self.sector_neutral = bool(sector_neutral)
        self.beta_scaled = bool(beta_scaled)
        self.beta_shrink = float(beta_shrink)
        self.membership = membership
        self.market_ticker = market_ticker
        self.rebalance_days = max(1, int(rebalance_days))
        self.borrow_bps = float(borrow_bps)
        self.gross_target = float(gross_target)
        self.per_name_cap = float(per_name_cap)
        self.capital = float(initial_capital)

        self._mkt_col = panel.tickers.index(market_ticker)
        self._uni_cols = [j for j, tk in enumerate(panel.tickers) if tk != market_ticker]
        self._uni_tickers = [panel.tickers[j] for j in self._uni_cols]
        self._uni_sectors = [self.sectors.get(tk) for tk in self._uni_tickers]

    # -- realized-vol scores at row t (uses rows <= t only) --------------------
    def _vols_at(self, t: int) -> dict[str, float]:
        if t - self.vol_window + 1 < 1:  # row 0 of returns is all-NaN
            return {}
        win = self.panel.window_returns(t, self.vol_window)
        mkt = win[:, self._mkt_col]
        uni = win[:, self._uni_cols]
        if self.sort_variable == "idio":
            vals = idiosyncratic_vol_scores(uni, mkt, self._uni_sectors)
        else:
            vals = realized_vol_scores(uni)
        d_iso = self.panel.dates[t].isoformat()
        out: dict[str, float] = {}
        for tk, v in zip(self._uni_tickers, vals):
            if not np.isfinite(v):
                continue
            if self.membership is not None and not self.membership.is_member(tk, d_iso):
                continue  # PIT episode gate -- name not in the effective snapshot
            out[tk] = float(v)
        return out

    def _weights_at(self, t: int) -> dict[str, float]:
        vols = self._vols_at(t)
        if not vols:
            return {}
        sectors_eff = self.sectors if self.sector_neutral else {tk: "ALL" for tk in vols}
        betas = None
        if self.beta_scaled:
            win = self.panel.window_returns(t, self.vol_window)
            bvals = shrunk_betas(win[:, self._uni_cols], win[:, self._mkt_col], self.beta_shrink)
            betas = {tk: float(b) for tk, b in zip(self._uni_tickers, bvals) if np.isfinite(b)}
        return target_weights(
            vols,
            sectors_eff,
            self.n_buckets,
            gross_target=self.gross_target,
            per_name_cap=self.per_name_cap,
            beta_scaled=self.beta_scaled,
            betas=betas,
        )

    # -- the run (inclusive row block; identical accounting to resmom) ----------
    def run_rows(self, start_idx: int, end_idx: int) -> LowVolResult:
        p = self.panel.prices
        col = {tk: j for j, tk in enumerate(self.panel.tickers)}
        res = LowVolResult()
        shares: dict[str, float] = {}
        eq_g = eq_n = self.capital
        borrow_daily = self.borrow_bps / 1e4 / float(M.TRADING_DAYS)
        n_rebalances = 0
        if start_idx < 1:
            raise ValueError("start_idx must be >= 1 (a prior close is needed for marking)")

        for t in range(start_idx, end_idx + 1):
            pnl = 0.0
            for tk, sh in shares.items():
                j = col[tk]
                a, b = p[t - 1, j], p[t, j]
                if np.isfinite(a) and np.isfinite(b):
                    pnl += sh * (b - a)

            cost = 0.0
            traded = 0.0
            if (t - start_idx) % self.rebalance_days == 0:
                tgt_w = self._weights_at(t)
                new_shares: dict[str, float] = {}
                for tk, w in tgt_w.items():
                    px = p[t, col[tk]]
                    if np.isfinite(px) and px > 0.0:
                        new_shares[tk] = w * self.capital / float(px)
                for tk, sh in shares.items():
                    if tk not in new_shares:
                        px = p[t, col[tk]]
                        if not np.isfinite(px):
                            new_shares[tk] = sh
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

            short_notional = 0.0
            for tk, sh in shares.items():
                if sh < 0.0:
                    px = p[t, col[tk]]
                    if np.isfinite(px):
                        short_notional += abs(sh) * float(px)
            borrow = short_notional * borrow_daily

            prev_n = eq_n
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
            res.turnover.append(float(traded / self.capital))
            res.daily_net_return.append(float(eq_n / prev_n - 1.0) if prev_n > 0.0 else 0.0)
            res.market_return.append(mkt_r)

        res.summary = self._summarize(res, n_rebalances)
        return res

    def run(self, start, end=None) -> LowVolResult:
        start = start if isinstance(start, date) else date.fromisoformat(str(start))
        dts = self.panel.dates
        s = next((i for i, d in enumerate(dts) if d >= start), None)
        if s is None:
            raise ValueError(f"no panel rows on/after {start}")
        s = max(s, 1)
        e = len(dts) - 1
        if end is not None:
            end = end if isinstance(end, date) else date.fromisoformat(str(end))
            e = max(s, next((i for i in range(len(dts) - 1, -1, -1) if dts[i] <= end), e))
        return self.run_rows(s, e)

    def _summarize(self, res: LowVolResult, n_rebalances: int) -> dict:
        net_r = res.daily_net_return
        gross_r = [float(x) for x in M.daily_return(res.equity_gross).tolist()]
        daily_pnl = [
            res.equity_net[i] - (res.equity_net[i - 1] if i else self.capital)
            for i in range(len(res.equity_net))
        ]
        avg_turn = _f(np.mean(res.turnover)) if res.turnover else None
        return {
            "n_days": len(res.dates),
            "n_rebalances": int(n_rebalances),
            "sharpe": M.sharpe(net_r),
            "total_return": M.total_return(res.equity_net),
            "max_drawdown": M.max_drawdown(res.equity_net),
            "profit_factor": _daily_pf(daily_pnl),
            "win_rate": _daily_hit(daily_pnl),
            "aligned_beta": _aligned_beta(net_r, res.market_return),
            "avg_daily_turnover": avg_turn,
            "annualized_turnover": _f(avg_turn * M.TRADING_DAYS) if avg_turn is not None else None,
            "gross": {
                "sharpe": M.sharpe(gross_r),
                "total_return": M.total_return(res.equity_gross),
                "max_drawdown": M.max_drawdown(res.equity_gross),
            },
            "config": {
                "vol_window": self.vol_window,
                "n_buckets": self.n_buckets,
                "sort_variable": self.sort_variable,
                "sector_neutral": self.sector_neutral,
                "beta_scaled": self.beta_scaled,
                "rebalance_days": self.rebalance_days,
                "borrow_bps": self.borrow_bps,
                "gross_target": self.gross_target,
                "per_name_cap": self.per_name_cap,
                "market_ticker": self.market_ticker,
                "slippage_bps": float(self.cost.slippage_bps),
                "pf_convention": "daily-P&L based (rebalanced book, no discrete round trips)",
            },
        }
