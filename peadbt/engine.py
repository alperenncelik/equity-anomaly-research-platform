"""peadbt/engine.py — deterministic point-in-time EVENT-DRIVEN PEAD backtester
(OFFLINE, base-edge). Mirrors backtest/engine.py's no-look-ahead discipline and
metrics reuse, but trades single-name earnings-drift positions instead of pairs.

For each business day D in [start, end], using ONLY data on/before D
(get_closes_asof — no look-ahead):
  1. mark open positions to D's close and exit any that have reached the fixed
     holding horizon (pead_max_hold_days trading days), or force-flush on the last
     day (end_of_backtest);
  2. OPEN new positions from events whose no-look-ahead entry day == D — direction
     = sign of the (already-gated) EPS surprise vs. pead_surprise_threshold; entry
     at D's CLOSE. Fixed notional per event (position_notional_pct × capital);
     positions OVERLAP (optionally capped by max_positions);
  3. record gross- and net-of-cost equity.

Entry timing (set in peadbt/events.py): BeforeMarket → tradable at the report-date
close; AfterMarket / unknown → the next trading day's close. P&L of a position =
direction · shares · (price_now − entry_price); costs (backtest/costs.py) hit entry
AND exit. Headline is NET, GROSS alongside. Everything returned is a native float /
JSON-safe (undefined → None); an event without a tradable close is skipped, never
guessed.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np

from analytics import metrics as M
from analytics.performance import benchmark_comparison
from backtest.costs import CostModel
from backtest.engine import business_days
from peadbt.events import EarningsEvent, entry_index
from peadbt.universe import (
    EPS_ONLY_CAVEAT,
    POINT_IN_TIME_CAVEAT,
    SURVIVORSHIP_CAVEAT,
)

log = logging.getLogger(__name__)

# Trading-day closes to request per as-of mark; we take the last (most recent close
# on/before D). >1 gives a weekend/holiday buffer so a mark day is never empty.
PRICE_LOOKBACK = 5


def _direction(surprise: float, threshold: float) -> Optional[str]:
    """long if surprise > +threshold, short if surprise < −threshold, else no trade."""
    if surprise > threshold:
        return "long"
    if surprise < -threshold:
        return "short"
    return None


@dataclass
class _OpenPosition:
    ticker: str
    side: str  # "long" | "short"
    surprise: float
    q: float  # shares (positive); signed exposure via `direction`
    entry_index: int
    entry_date: str
    entry_price: float
    entry_cost: float
    last_price: float

    @property
    def direction(self) -> int:
        return 1 if self.side == "long" else -1

    def unrealized_gross(self) -> float:
        return float(self.direction * self.q * (self.last_price - self.entry_price))

    def gross_notional(self) -> float:
        return float(self.q * self.last_price)


@dataclass
class PEADBacktestResult:
    dates: list[str] = field(default_factory=list)
    equity_gross: list[float] = field(default_factory=list)
    equity_net: list[float] = field(default_factory=list)
    round_trips: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class PEADBacktester:
    def __init__(
        self,
        market_data,
        settings,
        events: list[EarningsEvent],
        cost_model: Optional[CostModel] = None,
        benchmark: str = "SPY",
        *,
        surprise_threshold: Optional[float] = None,
        hold_days: Optional[int] = None,
        notional_pct: Optional[float] = None,
        capital: Optional[float] = None,
        max_positions: Optional[int] = None,
        max_gross_exposure: Optional[float] = None,
        universe_source: str = "pead_universe.txt",
        universe_size: Optional[int] = None,
    ) -> None:
        self.md = market_data
        self.s = settings
        self.events = list(events)
        self.cost = cost_model or CostModel.from_settings(settings)
        self.benchmark = benchmark
        self.threshold = (
            settings.pead_surprise_threshold if surprise_threshold is None else surprise_threshold
        )
        self.hold_days = settings.pead_max_hold_days if hold_days is None else int(hold_days)
        self.capital = float(settings.backtest_initial_capital if capital is None else capital)
        self.notional = (
            float(
                (settings.backtest_position_notional_pct if notional_pct is None else notional_pct)
            )
            * self.capital
        )
        self.max_positions = max_positions  # None = uncapped (base-edge default)
        # Total marked GROSS exposure cap as a multiple of capital (None = uncapped).
        # A new entry that would breach it is sized down to the remaining headroom
        # (skipped if none) — bounds book leverage without look-ahead.
        mge = settings.pead_max_gross_exposure if max_gross_exposure is None else max_gross_exposure
        self.max_gross_exposure = float(mge) if mge is not None else None
        self.universe_source = universe_source
        self.universe_size = universe_size

    # ── as-of close (point-in-time; last real close on/before d) ─────────────
    def _close_asof(self, ticker: str, d) -> Optional[float]:
        closes = self.md.get_closes_asof(ticker, d, PRICE_LOOKBACK)
        if not closes:
            return None
        px = float(closes[-1])
        return px if np.isfinite(px) and px > 0 else None

    def _open(
        self,
        ev: EarningsEvent,
        side: str,
        index: int,
        d,
        price: float,
        notional: float | None = None,
    ) -> _OpenPosition:
        q = (self.notional if notional is None else notional) / price
        entry_cost = self.cost.fill_cost(q * price, q)
        return _OpenPosition(
            ticker=ev.ticker,
            side=side,
            surprise=ev.surprise,
            q=q,
            entry_index=index,
            entry_date=d.isoformat(),
            entry_price=price,
            entry_cost=entry_cost,
            last_price=price,
        )

    def _close(self, pos: _OpenPosition, d, reason: str, held: int) -> dict:
        exit_cost = self.cost.fill_cost(pos.q * pos.last_price, pos.q)
        gross_pnl = pos.unrealized_gross()
        total_cost = pos.entry_cost + exit_cost
        return {
            "strategy": "pead",
            "ticker": pos.ticker,
            "side": pos.side,
            "surprise": round(float(pos.surprise), 6),
            "entry_date": pos.entry_date,
            "exit_date": d.isoformat(),
            "hold_days": int(held),
            "entry_price": float(pos.entry_price),
            "exit_price": float(pos.last_price),
            "entry_notional": float(pos.q * pos.entry_price),
            "gross_pnl": float(gross_pnl),
            "cost": float(total_cost),
            "pnl": float(gross_pnl - total_cost),  # NET (consumed by metrics)
            "exit_reason": reason,
        }

    # ── schedule entries (no look-ahead: from report_date only) ──────────────
    def _schedule(self, dates: list) -> tuple[dict, dict]:
        """Map business-day index → [(event, side)], plus skip counters. An entry on
        the FINAL day is un-enterable (it could never be held) → counted, not opened."""
        entries_on: dict[int, list[tuple[EarningsEvent, str]]] = {}
        counts = {"signals": 0, "skip_threshold": 0, "skip_out_of_range": 0, "long": 0, "short": 0}
        last_idx = len(dates) - 1
        for ev in self.events:
            side = _direction(ev.surprise, self.threshold)
            if side is None:
                counts["skip_threshold"] += 1
                continue
            counts["signals"] += 1
            idx = entry_index(ev.report_date, ev.before_market, dates)
            if idx is None or idx >= last_idx:
                counts["skip_out_of_range"] += 1
                continue
            entries_on.setdefault(idx, []).append((ev, side))
            counts[side] += 1
        return entries_on, counts

    def run(self, start, end) -> PEADBacktestResult:
        dates = business_days(start, end)
        res = PEADBacktestResult()
        if len(dates) < 2:
            res.summary = self._summarize(res, end, {}, {}, 0, 0.0)
            return res

        entries_on, counts = self._schedule(dates)
        open_positions: list[_OpenPosition] = []
        realized_gross = 0.0
        realized_net = 0.0
        skip_no_price = 0
        skip_capacity = 0
        skip_gross_cap = 0
        max_concurrent = 0
        gross_exposure_sum = 0.0
        cap_dollars = self.max_gross_exposure * self.capital if self.max_gross_exposure else None

        for i, d in enumerate(dates):
            is_last = i == len(dates) - 1

            # 1) mark + exit
            still_open: list[_OpenPosition] = []
            for pos in open_positions:
                px = self._close_asof(pos.ticker, d)
                if px is not None:
                    pos.last_price = px  # else keep last mark (never close on uncertainty)
                held = i - pos.entry_index
                reason = (
                    "end_of_backtest"
                    if is_last
                    else ("max_hold" if held >= self.hold_days else None)
                )
                if reason:
                    trip = self._close(pos, d, reason, held)
                    realized_gross += trip["gross_pnl"]
                    realized_net += trip["pnl"]
                    res.round_trips.append(trip)
                else:
                    still_open.append(pos)
            open_positions = still_open

            # 2) open new positions (never on the last day — nothing to mark after)
            if not is_last:
                for ev, side in entries_on.get(i, []):
                    if self.max_positions is not None and len(open_positions) >= self.max_positions:
                        skip_capacity += 1
                        continue
                    px = self._close_asof(ev.ticker, d)
                    if px is None:
                        skip_no_price += 1  # no tradable close → excluded, not guessed
                        continue
                    notional_this = self.notional
                    if cap_dollars is not None:
                        # Size the new leg to the book's remaining gross headroom (marked,
                        # includes same-day fills already appended). No look-ahead.
                        current_gross = sum(p.gross_notional() for p in open_positions)
                        headroom = cap_dollars - current_gross
                        if headroom <= 0:
                            skip_gross_cap += 1  # book full → no room, skip (not guessed)
                            continue
                        notional_this = min(self.notional, headroom)
                    open_positions.append(self._open(ev, side, i, d, px, notional_this))

            # 3) record equity
            unrealized_gross = sum(p.unrealized_gross() for p in open_positions)
            open_entry_costs = sum(p.entry_cost for p in open_positions)
            res.dates.append(d.isoformat())
            res.equity_gross.append(float(self.capital + realized_gross + unrealized_gross))
            res.equity_net.append(
                float(self.capital + realized_net + unrealized_gross - open_entry_costs)
            )
            max_concurrent = max(max_concurrent, len(open_positions))
            gross_exposure_sum += sum(p.gross_notional() for p in open_positions)

        extra_skips = {
            "skip_no_price": skip_no_price,
            "skip_capacity": skip_capacity,
            "skip_gross_cap": skip_gross_cap,
        }
        avg_gross_exposure = gross_exposure_sum / len(res.dates) if res.dates else 0.0
        res.summary = self._summarize(
            res, end, counts, extra_skips, max_concurrent, avg_gross_exposure
        )
        return res

    # ── metrics (reuse analytics/, never reimplement) ────────────────────────
    def _summarize(
        self,
        res: PEADBacktestResult,
        end_date,
        counts: dict,
        extra_skips: dict,
        max_concurrent: int,
        avg_gross_exposure: float,
    ) -> dict:
        eq_net = res.equity_net
        eq_gross = res.equity_gross
        ret_net = M.daily_return(eq_net)
        ret_gross = M.daily_return(eq_gross)
        total_cost = float(sum(t["cost"] for t in res.round_trips))
        traded = res.round_trips
        n_long_traded = sum(1 for t in traded if t["side"] == "long")
        surprises = [abs(t["surprise"]) for t in traded]

        summary = {
            "n_days": int(len(res.dates)),
            "n_events_total": int(len(self.events)),
            "n_signals": int(counts.get("signals", 0)),
            "n_round_trips": int(len(traded)),
            "n_long": int(n_long_traded),
            "n_short": int(len(traded) - n_long_traded),
            "avg_abs_surprise": (float(sum(surprises) / len(surprises)) if surprises else None),
            "skipped": {
                "below_threshold": int(counts.get("skip_threshold", 0)),
                "entry_out_of_range": int(counts.get("skip_out_of_range", 0)),
                "no_tradable_close": int(extra_skips.get("skip_no_price", 0)),
                "at_capacity": int(extra_skips.get("skip_capacity", 0)),
                "gross_cap_full": int(extra_skips.get("skip_gross_cap", 0)),
            },
            "max_concurrent_positions": int(max_concurrent),
            "avg_gross_exposure_pct": (
                float(avg_gross_exposure / self.capital) if self.capital else None
            ),
            "initial_capital": float(self.capital),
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
            "win_rate": M.win_rate(traded),
            "profit_factor": M.profit_factor(traded),
            # GROSS, side by side
            "gross": {
                "total_return": M.total_return(eq_gross),
                "sharpe": M.sharpe(ret_gross),
                "max_drawdown": M.max_drawdown(eq_gross),
            },
            "benchmark_symbol": self.benchmark,
            "config": {
                "surprise_threshold": float(self.threshold),
                "hold_days": int(self.hold_days),
                "notional_pct": float(self.notional / self.capital) if self.capital else None,
                "max_positions": self.max_positions,
                "max_gross_exposure": self.max_gross_exposure,
                "max_abs_surprise": float(self.s.pead_max_abs_surprise),
            },
            "universe_source": self.universe_source,
            "universe_size": self.universe_size,
            "notes": [
                "Headline metrics are NET of transaction costs; GROSS shown alongside.",
                "BASE-EDGE proof: raw EPS surprise only — no revenue/fundamental/"
                "sentiment filters, no ML. Surprise + gates reuse pead_strategy._eps_surprise.",
                EPS_ONLY_CAVEAT,
                POINT_IN_TIME_CAVEAT,
                SURVIVORSHIP_CAVEAT,
                "Entry timing: BeforeMarket → report-date close; AfterMarket/unknown → "
                "next trading-day close (conservative, no look-ahead).",
                f"Fixed notional {self.notional / self.capital:.0%} of capital per event; "
                f"positions OVERLAP"
                + (
                    f" (capped at {self.max_positions})."
                    if self.max_positions is not None
                    else " (UNCAPPED — gross exposure floats; see avg_gross_exposure_pct)."
                ),
                f"Holding horizon: {self.hold_days} trading days, exit at close "
                "(or end_of_backtest flush on the final day).",
                (
                    f"Gross exposure capped at {self.max_gross_exposure:.2g}x capital "
                    "(marginal entries sized to headroom, else skipped) — bounds book "
                    "leverage / drawdown."
                    if self.max_gross_exposure is not None
                    else "Gross exposure UNCAPPED (set pead_max_gross_exposure to bound it)."
                ),
            ],
        }

        # benchmark block (beta/alpha/IR vs SPY), reusing analytics.performance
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
            log.debug("[peadbt] benchmark unavailable: %s", e)
        summary.update(bench)
        return summary
