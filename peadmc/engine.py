"""peadmc/engine.py -- C2 event-loop backtester. Mirrors peadbt/engine.py's accounting EXACTLY
(fixed dollar notional per event; positions OVERLAP as an additive $ book; net equity subtracts
open entry costs; marks never close on a missing price), with two C2 changes:

  * ADV COST MODEL (peadmc/costs.ADVCostModel) replaces the flat-bps CostModel -- entry and exit
    fills are charged half_spread(tier) + k*sqrt(participation) on the order notional.
  * ADV PARTICIPATION CAP -- an order is sized down so order$ <= p_max * ADV$; a name with no
    usable ADV$ is SKIPPED (recorded), never guessed. Binding stats are reported.

Events are ALREADY PIT-gated by the driver (a name is present iff it is in the snapshot
effective for the event date). `tier_of` / `adv_of` are (ticker, report_date_iso) -> value maps
precomputed by the driver (tier from the effective snapshot; ADV$ = trailing-21d median dollar
volume). `side_filter` in {None,"long","short"} restricts which side is opened (for the
hedged-long headline and the long/short decomposition). NET metrics are headline; GROSS is
reported alongside -- the gross-to-net gap IS the finding.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from analytics import metrics as M
from backtest.engine import business_days

PRICE_LOOKBACK = 5


def _direction(surprise: float, threshold: float) -> str | None:
    if surprise > threshold:
        return "long"
    if surprise < -threshold:
        return "short"
    return None


@dataclass
class _Pos:
    ticker: str
    side: str
    q: float
    entry_index: int
    entry_date: str
    entry_price: float
    entry_cost: float
    tier: object
    adv: float
    participation: float
    capped: bool
    last_price: float

    @property
    def direction(self) -> int:
        return 1 if self.side == "long" else -1

    def unrealized_gross(self) -> float:
        return self.direction * self.q * (self.last_price - self.entry_price)

    def gross_notional(self) -> float:
        return self.q * self.last_price


@dataclass
class PeadMcResult:
    dates: list[str]
    equity_gross: list[float]
    equity_net: list[float]
    round_trips: list[dict]
    summary: dict = field(default_factory=dict)


class PeadMcBacktester:
    def __init__(
        self,
        market_data,
        events,
        adv_cost,
        tier_of: dict,
        adv_of: dict,
        *,
        surprise_threshold: float,
        hold_days: int,
        notional_pct: float,
        capital: float = 100_000.0,
        benchmark: str = "SPY",
        side_filter: str | None = None,
        max_gross_exposure: float | None = None,
    ) -> None:
        self.md = market_data
        self.events = list(events)
        self.cost = adv_cost
        self.tier_of = tier_of
        self.adv_of = adv_of
        self.threshold = float(surprise_threshold)
        self.hold_days = int(hold_days)
        self.notional = float(notional_pct) * float(capital)
        self.capital = float(capital)
        self.benchmark = benchmark
        self.side_filter = side_filter
        self.cap_dollars = float(max_gross_exposure) * self.capital if max_gross_exposure else None

    # -- prices ----------------------------------------------------------------
    def _close_asof(self, ticker: str, d) -> float | None:
        closes = self.md.get_closes_asof(ticker, d, PRICE_LOOKBACK)
        if not closes:
            return None
        px = float(closes[-1])
        return px if np.isfinite(px) and px > 0 else None

    @staticmethod
    def _entry_index(report_date, before_market: bool, dates) -> int | None:
        import bisect

        rd = report_date
        idx = bisect.bisect_left(dates, rd) if before_market else bisect.bisect_right(dates, rd)
        return idx if idx < len(dates) else None

    # -- schedule --------------------------------------------------------------
    def _schedule(self, dates) -> tuple[dict, dict]:
        entries: dict[int, list] = {}
        counts = {"below_threshold": 0, "side_filtered": 0, "entry_out_of_range": 0}
        for e in self.events:
            side = _direction(e.surprise, self.threshold)
            if side is None:
                counts["below_threshold"] += 1
                continue
            if self.side_filter and side != self.side_filter:
                counts["side_filtered"] += 1
                continue
            idx = self._entry_index(e.report_date, e.before_market, dates)
            if idx is None or idx >= len(dates) - 1:
                counts["entry_out_of_range"] += 1
                continue
            entries.setdefault(idx, []).append((e, side))
        return entries, counts

    # -- open / close ----------------------------------------------------------
    def _open(self, ev, side, i, d, price, notional):
        key = (ev.ticker, ev.report_date.isoformat())
        adv = self.adv_of.get(key)
        tier = self.tier_of.get(key)
        order, capped = self.cost.cap_notional(notional, adv)
        if order <= 0.0:  # no usable ADV$ -> untradeable under the cap; skip (recorded upstream)
            return None
        q = order / price
        part = self.cost.participation(order, adv) or 0.0
        entry_cost = self.cost.fill_cost(order, tier, adv)
        return _Pos(
            ticker=ev.ticker,
            side=side,
            q=q,
            entry_index=i,
            entry_date=str(d),
            entry_price=price,
            entry_cost=entry_cost,
            tier=tier,
            adv=float(adv),
            participation=part,
            capped=capped,
            last_price=price,
        )

    def _close(self, pos: _Pos, d, reason: str, held: int) -> dict:
        exit_notional = pos.q * pos.last_price
        exit_cost = self.cost.fill_cost(exit_notional, pos.tier, pos.adv)
        gross_pnl = pos.unrealized_gross()
        total_cost = pos.entry_cost + exit_cost
        return {
            "ticker": pos.ticker,
            "side": pos.side,
            "entry_date": pos.entry_date,
            "exit_date": str(d),
            "hold_days": held,
            "entry_price": pos.entry_price,
            "exit_price": pos.last_price,
            "entry_notional": pos.q * pos.entry_price,
            "gross_pnl": gross_pnl,
            "cost": total_cost,
            "pnl": gross_pnl - total_cost,
            "participation": pos.participation,
            "capped": pos.capped,
            "tier": pos.tier,
            "exit_reason": reason,
        }

    # -- the loop --------------------------------------------------------------
    def run(self, start, end) -> PeadMcResult:
        dates = business_days(start, end)
        entries_on, sched_counts = self._schedule(dates)
        open_pos: list[_Pos] = []
        realized_gross = 0.0
        realized_net = 0.0
        res = PeadMcResult(
            dates=[str(x) for x in dates], equity_gross=[], equity_net=[], round_trips=[]
        )
        skipped = {"no_price": 0, "no_adv": 0, "gross_cap_full": 0}
        n_opened = 0
        n_capped = 0
        parts: list[float] = []

        for i, d in enumerate(dates):
            is_last = i == len(dates) - 1
            # 1) mark + exit
            still: list[_Pos] = []
            for pos in open_pos:
                px = self._close_asof(pos.ticker, d)
                if px is not None:
                    pos.last_price = px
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
                    still.append(pos)
            open_pos = still

            # 2) open (never on last day)
            if not is_last:
                for ev, side in entries_on.get(i, []):
                    px = self._close_asof(ev.ticker, d)
                    if px is None:
                        skipped["no_price"] += 1
                        continue
                    # gross-exposure cap (first-come headroom sizing, per-side book)
                    order_notional = self.notional
                    if self.cap_dollars is not None:
                        headroom = self.cap_dollars - sum(p.gross_notional() for p in open_pos)
                        if headroom <= 0.0:
                            skipped["gross_cap_full"] += 1
                            continue
                        order_notional = min(self.notional, headroom)
                    pos = self._open(ev, side, i, d, px, order_notional)
                    if pos is None:
                        skipped["no_adv"] += 1
                        continue
                    open_pos.append(pos)
                    n_opened += 1
                    n_capped += int(pos.capped)
                    parts.append(pos.participation)

            # 3) equity
            unreal = sum(p.unrealized_gross() for p in open_pos)
            open_entry_costs = sum(p.entry_cost for p in open_pos)
            res.equity_gross.append(self.capital + realized_gross + unreal)
            res.equity_net.append(self.capital + realized_net + unreal - open_entry_costs)

        res.summary = self._summarize(res, sched_counts, skipped, n_opened, n_capped, parts, end)
        return res

    def _summarize(self, res, sched_counts, skipped, n_opened, n_capped, parts, end) -> dict:
        eq_net = res.equity_net or [self.capital]
        eq_gross = res.equity_gross or [self.capital]
        ret_net = M.daily_return(eq_net)
        traded = res.round_trips  # M.profit_factor / win_rate consume round-trip dicts (t["pnl"])
        pin = np.asarray(parts, dtype=float) if parts else np.asarray([], dtype=float)
        return {
            "n_round_trips": len(res.round_trips),
            "n_opened": n_opened,
            "n_capped": n_capped,
            "pct_capped": (100.0 * n_capped / n_opened) if n_opened else None,
            "avg_participation": float(np.mean(pin)) if pin.size else None,
            "median_participation": float(np.median(pin)) if pin.size else None,
            "max_participation": float(np.max(pin)) if pin.size else None,
            "skipped": {**sched_counts, **skipped},
            "sharpe": M.sharpe(ret_net),
            "total_return": M.total_return(eq_net),
            "max_drawdown": M.max_drawdown(eq_net),
            "profit_factor": M.profit_factor(traded),
            "win_rate": M.win_rate(traded),
            "final_equity_net": float(eq_net[-1]),
            "final_equity_gross": float(eq_gross[-1]),
            "total_costs": float(sum(t["cost"] for t in res.round_trips)),
            "gross": {
                "sharpe": M.sharpe(M.daily_return(eq_gross)),
                "total_return": M.total_return(eq_gross),
                "max_drawdown": M.max_drawdown(eq_gross),
            },
            "config": {
                "surprise_threshold": self.threshold,
                "hold_days": self.hold_days,
                "side_filter": self.side_filter,
            },
        }
