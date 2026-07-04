"""resmom/engine.py -- deterministic, point-in-time backtester for the
sector-neutral, dollar-neutral residual-momentum book (H2).

Mirrors lowbeta/engine.py: reuses the statarb Panel (dates x tickers, NaN =
missing, never filled). For each simulated day t the engine uses ONLY rows
<= t (window_returns slices backward from t; trades execute at t's close) --
no look-ahead by construction.

Accounting (identical to the other offline engines):
  * P&L on day t marks the shares held BEFORE t's rebalance from close t-1 to
    close t (a rebalance at t's close earns/loses from t+1 onward).
  * A NaN price contributes 0 P&L that day and the position is carried; a name
    that cannot be priced at a rebalance cannot be traded (held, not guessed).
  * NET subtracts: fill costs (CostModel, entry AND exit sides of every trade)
    at each rebalance, plus a daily borrow accrual of borrow_bps on the
    end-of-day short notional.
  * GROSS is the same book with zero costs/borrow.

Aligned beta: book returns and market returns come from the SAME panel rows,
so the realized-beta diagnostic is date-aligned by construction.

`residualize=False` runs the SAME book on raw (non-residualized) momentum --
the pre-declared construction-bias diagnostic; it is reported, never selected.

Profit factor / hit rate are DAILY-P&L based (disclosed: a rebalanced book has
no discrete round trips). Native floats / None in every summary (JSON-safe).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from analytics import metrics as M
from backtest.costs import CostModel
from resmom.params import (
    BORROW_BPS_HEADLINE,
    GROSS_TARGET,
    MARKET_TICKER,
    PER_NAME_CAP,
    REBALANCE_DAYS,
    RESID_WINDOW,
)
from resmom.portfolio import target_weights
from resmom.signal import residual_momentum_scores
from statarb.data_panel import Panel

log = logging.getLogger(__name__)


def _f(x) -> float | None:
    """Native float or None (JSON-safe; NaN/inf -> None)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _daily_pf(pnl: list[float]) -> float | None:
    wins = sum(p for p in pnl if p > 0.0)
    losses = sum(p for p in pnl if p < 0.0)
    if losses == 0.0:
        return None  # undefined, not inf
    return _f(wins / abs(losses))


def _daily_hit(pnl: list[float]) -> float | None:
    nz = [p for p in pnl if p != 0.0]
    if not nz:
        return None
    return _f(sum(1 for p in nz if p > 0.0) / len(nz))


def _aligned_beta(book_ret: list[float], mkt_ret: list[float]) -> float | None:
    """Realized beta of book vs market on IDENTICAL panel rows (date-aligned by
    construction). None if degenerate."""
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
class ResMomResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    turnover: list[float] = field(default_factory=list)  # traded notional / capital
    daily_net_return: list[float] = field(default_factory=list)
    market_return: list[float] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


class ResMomBacktester:
    def __init__(
        self,
        panel: Panel,
        sectors: dict[str, str | None],
        cost_model: CostModel | None = None,
        *,
        form_start_m: int = 12,
        form_end_m: int = 2,
        n_buckets: int = 5,
        residualize: bool = True,
        resid_window: int = RESID_WINDOW,
        market_ticker: str = MARKET_TICKER,
        rebalance_days: int = REBALANCE_DAYS,
        borrow_bps: float = BORROW_BPS_HEADLINE,
        gross_target: float = GROSS_TARGET,
        per_name_cap: float = PER_NAME_CAP,
        initial_capital: float = 100_000.0,
    ) -> None:
        if market_ticker not in panel.tickers:
            raise ValueError(f"market ticker {market_ticker!r} must be a panel column")
        self.panel = panel
        self.sectors = dict(sectors)
        self.cost = cost_model or CostModel()
        self.form_start_m = int(form_start_m)
        self.form_end_m = int(form_end_m)
        self.n_buckets = int(n_buckets)
        self.residualize = bool(residualize)
        self.resid_window = int(resid_window)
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

    # -- signals at row t (uses rows <= t only) --------------------------------
    def _scores_at(self, t: int) -> dict[str, float]:
        if t - self.resid_window + 1 < 1:  # row 0 of returns is all-NaN
            return {}
        win = self.panel.window_returns(t, self.resid_window)
        mkt = win[:, self._mkt_col]
        uni = win[:, self._uni_cols]
        vals = residual_momentum_scores(
            uni,
            mkt,
            self._uni_sectors,
            self.form_start_m,
            self.form_end_m,
            residualize=self.residualize,
        )
        return {tk: float(v) for tk, v in zip(self._uni_tickers, vals) if np.isfinite(v)}

    def _weights_at(self, t: int) -> dict[str, float]:
        scores = self._scores_at(t)
        if not scores:
            return {}
        return target_weights(
            scores,
            self.sectors,
            self.n_buckets,
            gross_target=self.gross_target,
            per_name_cap=self.per_name_cap,
        )

    # -- the run (inclusive row block) ------------------------------------------
    def run_rows(self, start_idx: int, end_idx: int) -> ResMomResult:
        p = self.panel.prices
        col = {tk: j for j, tk in enumerate(self.panel.tickers)}
        res = ResMomResult()

        shares: dict[str, float] = {}  # signed shares currently held
        eq_g = self.capital
        eq_n = self.capital
        borrow_daily = self.borrow_bps / 1e4 / float(M.TRADING_DAYS)
        n_rebalances = 0

        if start_idx < 1:
            raise ValueError("start_idx must be >= 1 (a prior close is needed for marking)")

        for t in range(start_idx, end_idx + 1):
            # 1) mark yesterday's book close(t-1) -> close(t)
            pnl = 0.0
            for tk, sh in shares.items():
                j = col[tk]
                a, b = p[t - 1, j], p[t, j]
                if np.isfinite(a) and np.isfinite(b):
                    pnl += sh * (b - a)

            # 2) rebalance at t's close on schedule
            cost = 0.0
            traded = 0.0
            if (t - start_idx) % self.rebalance_days == 0:
                tgt_w = self._weights_at(t)
                new_shares: dict[str, float] = {}
                for tk, w in tgt_w.items():
                    px = p[t, col[tk]]
                    if np.isfinite(px) and px > 0.0:
                        new_shares[tk] = w * self.capital / float(px)
                # carry unpriceable existing names (cannot trade, never guess)
                for tk, sh in shares.items():
                    if tk not in new_shares:
                        px = p[t, col[tk]]
                        if not np.isfinite(px):
                            new_shares[tk] = sh
                # fills = share deltas at t's close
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

            # 3) borrow accrual on end-of-day short notional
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

    def run(self, start, end=None) -> ResMomResult:
        """Date-based convenience wrapper around run_rows."""
        start = start if isinstance(start, date) else date.fromisoformat(str(start))
        dts = self.panel.dates
        s = next((i for i, d in enumerate(dts) if d >= start), None)
        if s is None:
            raise ValueError(f"no panel rows on/after {start}")
        s = max(s, 1)  # need a prior close for day-1 marking
        e = len(dts) - 1
        if end is not None:
            end = end if isinstance(end, date) else date.fromisoformat(str(end))
            e = max(s, next((i for i in range(len(dts) - 1, -1, -1) if dts[i] <= end), e))
        return self.run_rows(s, e)

    # -- summary (native floats / None) ------------------------------------------
    def _summarize(self, res: ResMomResult, n_rebalances: int) -> dict:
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
                "form_start_m": self.form_start_m,
                "form_end_m": self.form_end_m,
                "n_buckets": self.n_buckets,
                "residualize": self.residualize,
                "resid_window": self.resid_window,
                "rebalance_days": self.rebalance_days,
                "borrow_bps": self.borrow_bps,
                "gross_target": self.gross_target,
                "per_name_cap": self.per_name_cap,
                "market_ticker": self.market_ticker,
                "slippage_bps": float(self.cost.slippage_bps),
                "pf_convention": "daily-P&L based (rebalanced book, no discrete round trips)",
            },
        }
