"""microlite/engine.py -- daily-rebalance quintile L/S backtester with the REALISTIC ADV cost.

Reproduces the cashprof accounting (dollar- + sector-neutral quintile long/short on cross-
sectionally z-scored PIT-eligible names, daily marking, aligned book-vs-SPY beta on IDENTICAL
rows) but drives it from a DAILY OHLCV panel with a fast rebalance cadence, and charges the
REALISTIC ADV cost model (peadmc.costs.ADVCostModel -- half-spread + sqrt-impact on the traded
notional, ADV$ = trailing-median dollar volume) plus short borrow. These signals are high-
turnover, so NET (post-cost) performance is the gate; GROSS is reported alongside. The score_fn
is the only signal-specific input, so every signal runs through the identical machinery.
Dependency-injected; native floats / None.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from analytics import metrics as M
from cashprof.engine import _aligned_beta, _daily_pf, _f
from cashprof.portfolio import cross_sectional_zscore, target_weights
from microlite.signals import (
    AMIHUD_LOOKBACK,
    MIN_WINDOW_OBS,
    OVERNIGHT_LOOKBACK,
    REVERSAL_LAG,
    amihud_score,
    overnight_score,
    reversal_score,
)
from peadmc.params import BORROW_BPS_HEADLINE

DEFAULT_TIER = 2  # conservative mid-tier half-spread; the sqrt-impact term is tier-independent


# ── score factories: (panel, t) -> {ticker: score}; HIGH score = LONG top quintile ──
def overnight_scorer(lookback: int = OVERNIGHT_LOOKBACK, min_obs: int = MIN_WINDOW_OBS):
    def score(panel, t):
        lo = max(0, t - lookback + 1)
        out = {}
        for j, tk in enumerate(panel.tickers):
            if tk == panel.market_ticker:
                continue
            s = overnight_score(panel.overnight[lo : t + 1, j].tolist(), min_obs=min_obs)
            if s is not None:
                out[tk] = s
        return out

    return score


def reversal_scorer(lag: int = REVERSAL_LAG):
    def score(panel, t):
        out = {}
        if t - lag < 0:
            return out
        for j, tk in enumerate(panel.tickers):
            if tk == panel.market_ticker:
                continue
            s = reversal_score(panel.adj_close[t, j], panel.adj_close[t - lag, j])
            if s is not None:
                out[tk] = s
        return out

    return score


def amihud_scorer(lookback: int = AMIHUD_LOOKBACK, min_obs: int = MIN_WINDOW_OBS):
    def score(panel, t):
        lo = max(0, t - lookback + 1)
        out = {}
        for j, tk in enumerate(panel.tickers):
            if tk == panel.market_ticker:
                continue
            s = amihud_score(
                np.abs(panel.daily_ret[lo : t + 1, j]).tolist(),
                panel.dollar_vol[lo : t + 1, j].tolist(),
                min_obs=min_obs,
            )
            if s is not None:
                out[tk] = s
        return out

    return score


@dataclass
class MicroLiteResult:
    dates: list = field(default_factory=list)
    equity_gross: list = field(default_factory=list)
    equity_net: list = field(default_factory=list)
    turnover: list = field(default_factory=list)
    daily_net_return: list = field(default_factory=list)
    daily_gross_return: list = field(default_factory=list)
    market_return: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)


class MicroLiteBacktester:
    def __init__(
        self,
        panel,
        sectors: dict,
        score_fn,
        *,
        adv_cost,
        rebalance_days: int,
        tier: int = DEFAULT_TIER,
        n_buckets: int = 5,
        sector_neutral: bool = True,
        gross_target: float = 1.0,
        per_name_cap: float = 0.02,
        min_sector_names: int = 5,
        adv_window: int = 21,
        borrow_bps: float = BORROW_BPS_HEADLINE,
        initial_capital: float = 100_000.0,
        warmup: int | None = None,
    ) -> None:
        if panel.market_ticker not in panel.tickers:
            raise ValueError(f"market ticker {panel.market_ticker!r} must be a panel column")
        self.panel = panel
        self.sectors = dict(sectors)
        self.score_fn = score_fn
        self.cost = adv_cost
        self.rebalance_days = max(1, int(rebalance_days))
        self.tier = tier
        self.n_buckets = int(n_buckets)
        self.sector_neutral = bool(sector_neutral)
        self.gross_target = float(gross_target)
        self.per_name_cap = float(per_name_cap)
        self.min_sector_names = int(min_sector_names)
        self.adv_window = int(adv_window)
        self.borrow_bps = float(borrow_bps)
        self.capital = float(initial_capital)
        self.warmup = int(warmup) if warmup is not None else (max(OVERNIGHT_LOOKBACK, AMIHUD_LOOKBACK, adv_window) + 5)
        self._mkt_col = panel.tickers.index(panel.market_ticker)
        self._col = {tk: j for j, tk in enumerate(panel.tickers)}

    def _adv_at(self, t: int, j: int) -> float | None:
        lo = max(0, t - self.adv_window + 1)
        win = self.panel.dollar_vol[lo : t + 1, j]
        win = win[np.isfinite(win)]
        return float(np.median(win)) if win.size else None

    def _weights_at(self, t: int) -> tuple[dict, int]:
        scores = {tk: v for tk, v in self.score_fn(self.panel, t).items() if np.isfinite(v)}
        n_eligible = len(scores)
        if not scores:
            return {}, 0
        z = cross_sectional_zscore(scores)
        sectors_eff = self.sectors if self.sector_neutral else {tk: "ALL" for tk in z}
        w = target_weights(
            z, sectors_eff, self.n_buckets,
            gross_target=self.gross_target, per_name_cap=self.per_name_cap, min_sector_names=self.min_sector_names,
        )
        return w, n_eligible

    def run(self, start_iso: str | None = None) -> MicroLiteResult:
        dates = self.panel.dates
        p = self.panel.adj_close
        res = MicroLiteResult()
        if len(dates) <= self.warmup + 1:
            res.summary = self._summarize(res, 0)
            return res
        start_idx = self.warmup
        if start_iso is not None:
            start_idx = max(start_idx, next((i for i, d in enumerate(dates) if d >= start_iso), start_idx))
        start_idx = max(start_idx, 1)
        end_idx = len(dates) - 1

        shares: dict[str, float] = {}
        eq_g = eq_n = self.capital
        borrow_daily = self.borrow_bps / 1e4 / float(M.TRADING_DAYS)
        n_rebalances = 0
        for t in range(start_idx, end_idx + 1):
            pnl = 0.0
            for tk, sh in shares.items():
                j = self._col[tk]
                a, b = p[t - 1, j], p[t, j]
                if np.isfinite(a) and np.isfinite(b):
                    pnl += sh * (b - a)

            cost = traded = 0.0
            if (t - start_idx) % self.rebalance_days == 0:
                tgt_w, _ = self._weights_at(t)
                new_shares: dict[str, float] = {}
                for tk, w in tgt_w.items():
                    px = p[t, self._col[tk]]
                    if np.isfinite(px) and px > 0.0:
                        new_shares[tk] = w * self.capital / float(px)
                for tk, sh in shares.items():  # carry a NaN-priced name (cannot trade it)
                    if tk not in new_shares and not np.isfinite(p[t, self._col[tk]]):
                        new_shares[tk] = sh
                for tk in set(shares) | set(new_shares):
                    j = self._col[tk]
                    px = p[t, j]
                    if not np.isfinite(px):
                        continue
                    d_sh = new_shares.get(tk, 0.0) - shares.get(tk, 0.0)
                    if d_sh != 0.0:
                        notional = abs(d_sh) * float(px)
                        traded += notional
                        cost += self.cost.fill_cost(notional, self.tier, self._adv_at(t, j))
                shares = {tk: sh for tk, sh in new_shares.items() if sh != 0.0}
                n_rebalances += 1
                res.turnover.append(float(traded / self.capital))

            short_notional = 0.0
            for tk, sh in shares.items():
                if sh < 0.0:
                    px = p[t, self._col[tk]]
                    if np.isfinite(px):
                        short_notional += abs(sh) * float(px)
            borrow = short_notional * borrow_daily

            prev_g, prev_n = eq_g, eq_n
            eq_g += pnl
            eq_n += pnl - cost - borrow
            ma, mb = p[t - 1, self._mkt_col], p[t, self._mkt_col]
            mkt_r = (float(mb) / float(ma) - 1.0 if np.isfinite(ma) and np.isfinite(mb) and ma > 0.0 else float("nan"))
            res.dates.append(dates[t])
            res.equity_gross.append(float(eq_g))
            res.equity_net.append(float(eq_n))
            res.daily_net_return.append(float(eq_n / prev_n - 1.0) if prev_n > 0.0 else 0.0)
            res.daily_gross_return.append(float(eq_g / prev_g - 1.0) if prev_g > 0.0 else 0.0)
            res.market_return.append(mkt_r)

        res.summary = self._summarize(res, n_rebalances)
        return res

    def _summarize(self, res: MicroLiteResult, n_rebalances: int) -> dict:
        net_r = res.daily_net_return
        daily_pnl = [
            res.equity_net[i] - (res.equity_net[i - 1] if i else self.capital) for i in range(len(res.equity_net))
        ]
        beta = _aligned_beta(net_r, res.market_return)
        avg_turn = _f(np.mean(res.turnover)) if res.turnover else None
        rebs_per_year = float(M.TRADING_DAYS) / float(self.rebalance_days)
        return {
            "n_days": len(res.dates),
            "n_rebalances": int(n_rebalances),
            "net_sharpe": M.sharpe(net_r),
            "gross_sharpe": M.sharpe(res.daily_gross_return),
            "max_drawdown": M.max_drawdown(res.equity_net),
            "gross_max_drawdown": M.max_drawdown(res.equity_gross),
            "profit_factor": _daily_pf(daily_pnl),
            "aligned_beta": beta,
            "aligned_abs_beta": abs(beta) if beta is not None else None,
            "total_return_net": M.total_return(res.equity_net),
            "total_return_gross": M.total_return(res.equity_gross),
            "avg_turnover_per_rebalance": avg_turn,
            "annualized_turnover": _f(avg_turn * rebs_per_year) if avg_turn is not None else None,
            "n_observations": len(net_r),
            "rebalance_days": self.rebalance_days,
        }
