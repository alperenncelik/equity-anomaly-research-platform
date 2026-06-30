"""
backtest/engine.py — deterministic point-in-time pairs backtester (OFFLINE).

For each business day D in [start, end] the engine, using ONLY data on/before D
(get_closes_asof — no look-ahead):
  1. marks open pair positions to market and applies the exit rule
     (mean reversion |z| <= z_exit, or the max-hold safety cap);
  2. opens new pair positions from the as-of signals (beta-neutral sizing), one
     per pair, capped by risk_max_positions_per_strategy;
  3. records gross- and net-of-cost equity.

Sizing: gross notional per pair = position_notional_pct * initial_capital, split
so q_b = beta * q_a (beta-neutral). P&L of a pair = direction * q_a * Δspread,
direction = +1 for a long spread, -1 for a short. Costs (backtest/costs.py) hit
entry AND exit of both legs; the headline result is NET, with GROSS alongside.

Everything returned is a native float / JSON-safe (undefined → None). No
fabrication: a pair without enough history on D is skipped, not guessed.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Callable, Optional

import numpy as np

from analytics import metrics as M
from analytics.performance import benchmark_comparison
from backtest.costs import CostModel
from backtest.signals import AsofSignal, generate_asof_signals
from connectors.market_data import MarketDataService
from risk.pairs_rules import pairs_exit_reason
from strategies.pairs_trading import COINT_P_THRESHOLD, _cointegration_pvalue, _spread_zscore

log = logging.getLogger(__name__)


def business_days(start, end) -> list[date]:
    """Weekday dates in [start, end] inclusive (Mon–Fri). Holidays are not
    modeled — get_closes_asof returns the actual last trading-day close, so a
    market holiday simply reuses the prior close (no spurious signal)."""
    d0 = date.fromisoformat(str(start)) if not isinstance(start, date) else start
    d1 = date.fromisoformat(str(end)) if not isinstance(end, date) else end
    out: list[date] = []
    d = d0
    while d <= d1:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


@dataclass
class _OpenPosition:
    pair: tuple[str, str]
    side: str  # "long" | "short" (spread)
    beta: float
    q_a: float  # shares of leg_a (q_b = beta * q_a)
    entry_index: int
    entry_date: date
    entry_spread: float
    entry_price_a: float
    entry_price_b: float
    entry_cost: float
    last_spread: float  # most recent mark
    last_price_a: float
    last_price_b: float

    @property
    def direction(self) -> int:
        return 1 if self.side == "long" else -1

    def unrealized_gross(self) -> float:
        return float(self.direction * self.q_a * (self.last_spread - self.entry_spread))


@dataclass
class BacktestResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    round_trips: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class PairsBacktester:
    def __init__(
        self,
        market_data: MarketDataService,
        settings,
        cost_model: Optional[CostModel] = None,
        regime: str = "risk_on",
        z_entry: Optional[float] = None,
        z_exit: Optional[float] = None,
        z_stop: Optional[float] = None,
        benchmark: str = "SPY",
        is_cointegrated: Optional[Callable[..., bool]] = None,
        cointegration_pvalue: Optional[Callable[..., Optional[float]]] = None,
        coint_threshold: float = COINT_P_THRESHOLD,
    ) -> None:
        self.md = market_data
        self.s = settings
        self.cost = cost_model or CostModel.from_settings(settings)
        self.regime = regime
        self.z_entry = settings.pairs_z_entry if z_entry is None else z_entry
        self.z_exit = settings.pairs_z_exit if z_exit is None else z_exit
        self.z_stop = settings.pairs_z_stop if z_stop is None else z_stop
        self.benchmark = benchmark
        self.is_cointegrated = is_cointegrated
        # Cointegration p-value for the OPEN-position re-validation (risk overlay).
        # DI so tests can pin it; default is the real Engle-Granger p-value.
        self.cointegration_pvalue = cointegration_pvalue or _cointegration_pvalue
        self.coint_threshold = coint_threshold
        self.initial_capital = float(settings.backtest_initial_capital)
        self.notional = float(settings.backtest_position_notional_pct) * self.initial_capital
        self.max_positions = int(settings.risk_max_positions_per_strategy)
        self.max_hold = int(settings.backtest_max_hold_days)

    # ── per-position mark (uses the FIXED entry beta) ────────────────────────────
    def _measure(self, pos: _OpenPosition, end_date):
        """Re-measure an open position as-of end_date over the formation window
        (point-in-time): z (on the zscore window, with the FIXED entry beta) and the
        cointegration p-value (re-validation, on the raw legs — None when there
        aren't enough obs, so a thin window never forces a coint exit). Returns
        (z, spread_now, price_a, price_b, coint_p) or None when even z can't be
        computed (position then left as-is)."""
        leg_a, leg_b = pos.pair
        lookback = self.s.pairs_formation_days
        a = self.md.get_closes_asof(leg_a, end_date, lookback)
        b = self.md.get_closes_asof(leg_b, end_date, lookback)
        n = min(len(a), len(b))
        if n < 2:
            return None
        a_arr = np.asarray(a[-n:], dtype=float)
        b_arr = np.asarray(b[-n:], dtype=float)
        spread = a_arr - pos.beta * b_arr
        z = _spread_zscore(spread, window=self.s.pairs_zscore_days)
        # Re-validate cointegration only with enough history (else UNKNOWN → None).
        coint_p = (
            self.cointegration_pvalue(a_arr, b_arr) if n >= self.s.pairs_min_observations else None
        )
        coint_p = float(coint_p) if coint_p is not None else None
        return float(z), float(spread[-1]), float(a_arr[-1]), float(b_arr[-1]), coint_p

    def _open(self, sig: AsofSignal, index: int, d: date) -> Optional[_OpenPosition]:
        beta = sig.hedge_ratio
        denom = sig.price_a + beta * sig.price_b
        if not np.isfinite(denom) or denom <= 0:
            # Can't size a sensible beta-neutral position — skip, don't fabricate.
            return None
        q_a = self.notional / denom
        q_b = beta * q_a
        entry_cost = self.cost.fill_cost(q_a * sig.price_a, q_a) + self.cost.fill_cost(
            q_b * sig.price_b, q_b
        )
        return _OpenPosition(
            pair=sig.pair,
            side=sig.side,
            beta=beta,
            q_a=q_a,
            entry_index=index,
            entry_date=d,
            entry_spread=sig.spread,
            entry_price_a=sig.price_a,
            entry_price_b=sig.price_b,
            entry_cost=entry_cost,
            last_spread=sig.spread,
            last_price_a=sig.price_a,
            last_price_b=sig.price_b,
        )

    def _close(self, pos: _OpenPosition, d: date, reason: str) -> dict:
        q_b = pos.beta * pos.q_a
        exit_cost = self.cost.fill_cost(pos.q_a * pos.last_price_a, pos.q_a) + self.cost.fill_cost(
            q_b * pos.last_price_b, q_b
        )
        gross_pnl = pos.unrealized_gross()
        total_cost = pos.entry_cost + exit_cost
        return {
            "strategy": "pairs",
            "pair": list(pos.pair),
            "side": pos.side,
            "entry_date": pos.entry_date.isoformat(),
            "exit_date": d.isoformat(),
            "hold_days": int(0),  # filled by caller (index-based)
            "gross_pnl": float(gross_pnl),
            "cost": float(total_cost),
            "pnl": float(gross_pnl - total_cost),  # NET (consumed by metrics)
            "exit_reason": reason,
        }

    def run(self, start, end) -> BacktestResult:
        dates = business_days(start, end)
        res = BacktestResult()
        if not dates:
            return res

        open_positions: dict[tuple[str, str], _OpenPosition] = {}
        realized_gross = 0.0
        realized_net = 0.0

        for i, d in enumerate(dates):
            is_last = i == len(dates) - 1
            exited_today: set[tuple[str, str]] = set()

            # 1) mark + exit existing positions
            for pair, pos in list(open_positions.items()):
                m = self._measure(pos, d)
                if m is not None:
                    z, spread_now, pa, pb, coint_p = m
                    pos.last_spread, pos.last_price_a, pos.last_price_b = spread_now, pa, pb
                else:
                    z, coint_p = None, None  # can't measure → never close on uncertainty
                held = i - pos.entry_index
                # Shared decision (same helper the live monitor uses): stop_loss /
                # cointegration_break / mean_reversion / max_hold. end_of_backtest is
                # a backtest-only forced flush on the final day.
                if is_last:
                    reason = "end_of_backtest"
                else:
                    reason = pairs_exit_reason(
                        z=z,
                        coint_p=coint_p,
                        hold_days=held,
                        z_exit=self.z_exit,
                        z_stop=self.z_stop,
                        coint_threshold=self.coint_threshold,
                        max_hold=self.max_hold,
                    )
                if reason:
                    trip = self._close(pos, d, reason)
                    trip["hold_days"] = int(held)
                    realized_gross += trip["gross_pnl"]
                    realized_net += trip["pnl"]
                    res.round_trips.append(trip)
                    del open_positions[pair]
                    exited_today.add(pair)

            # 2) open new positions from as-of signals (skip last day — nothing to mark)
            if not is_last:
                signals = generate_asof_signals(
                    self.md,
                    d,
                    self.s,
                    regime=self.regime,
                    z_entry=self.z_entry,
                    is_cointegrated=self.is_cointegrated,
                    z_stop=self.z_stop,
                )
                for sig in signals:
                    if sig.pair in open_positions or sig.pair in exited_today:
                        continue
                    if len(open_positions) >= self.max_positions:
                        break
                    pos = self._open(sig, i, d)
                    if pos is not None:
                        open_positions[sig.pair] = pos

            # 3) record equity (gross marks open positions; net also nets unpaid entry costs)
            unrealized_gross = sum(p.unrealized_gross() for p in open_positions.values())
            open_entry_costs = sum(p.entry_cost for p in open_positions.values())
            res.dates.append(d.isoformat())
            res.equity_gross.append(float(self.initial_capital + realized_gross + unrealized_gross))
            res.equity_net.append(
                float(self.initial_capital + realized_net + unrealized_gross - open_entry_costs)
            )

        res.summary = self._summarize(res, end)
        return res

    # ── metrics (reuse analytics/, never reimplement) ────────────────────────────
    def _summarize(self, res: BacktestResult, end_date) -> dict:
        eq_net = res.equity_net
        eq_gross = res.equity_gross
        ret_net = M.daily_return(eq_net)
        ret_gross = M.daily_return(eq_gross)
        total_cost = float(sum(t["cost"] for t in res.round_trips))

        summary = {
            "n_days": int(len(res.dates)),
            "n_round_trips": int(len(res.round_trips)),
            "initial_capital": float(self.initial_capital),
            "final_equity_net": float(eq_net[-1]) if eq_net else None,
            "final_equity_gross": float(eq_gross[-1]) if eq_gross else None,
            "total_costs": total_cost,
            # headline = NET of costs
            "total_return": M.total_return(eq_net),
            "volatility": M.volatility(ret_net),
            "sharpe": M.sharpe(ret_net),
            "sortino": M.sortino(ret_net),
            "max_drawdown": M.max_drawdown(eq_net),
            "calmar": M.calmar(ret_net, eq_net),
            "win_rate": M.win_rate(res.round_trips),
            "profit_factor": M.profit_factor(res.round_trips),
            # GROSS, side by side
            "gross": {
                "total_return": M.total_return(eq_gross),
                "sharpe": M.sharpe(ret_gross),
                "max_drawdown": M.max_drawdown(eq_gross),
            },
            "benchmark_symbol": self.benchmark,
            "universe_pairs": None,  # set below
            "notes": [
                "Headline metrics are NET of transaction costs.",
                "Universe = fixed CANDIDATE_PAIRS (survivorship bias: no delisted names).",
                "Point-in-time: each day uses only get_closes_asof(<=D); no look-ahead.",
                "Regime overlay not replayed (assumes risk_on).",
                f"Risk overlay: exit on |z|>={self.z_stop} (stop_loss) or coint p>"
                f"{self.coint_threshold} (cointegration_break); entry capped at |z|<{self.z_stop}.",
            ],
        }

        # benchmark block (beta/alpha/IR vs SPY), reusing analytics.performance
        from strategies.pairs_trading import CANDIDATE_PAIRS

        summary["universe_pairs"] = int(len(CANDIDATE_PAIRS))
        bench = {
            k: None
            for k in ("beta", "alpha", "excess_return", "tracking_error", "information_ratio")
        }
        try:
            if np.asarray(ret_net).size:
                closes = self.md.get_closes_asof(self.benchmark, end_date, len(eq_net) + 5)
                bench_ret = M.daily_return(closes)
                bench = benchmark_comparison(ret_net, bench_ret)
        except Exception as e:
            log.debug("[backtest] benchmark unavailable: %s", e)
        summary.update(bench)
        return summary
