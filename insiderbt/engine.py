"""insiderbt/engine.py -- event-loop backtester for the insider cluster-buy LONG book.

Accounting mirrors peadmc/engine.py EXACTLY (fixed dollar notional per event; positions OVERLAP
as an additive $ book; net equity subtracts open entry costs; marks NEVER close on a missing
price; first-come headroom sizing against a per-side gross cap; ADV participation cap sizes an
order down and a name with no usable ADV$ is SKIPPED, never guessed). peadmc is frozen and
imported read-only for the cost model.

Two deliberate differences from peadmc, both fixed in insiderbt/design.py before this run:
  * ENTRY FILL is the ADJUSTED OPEN of the first trading day strictly after the event date
    (peadmc enters at a close because its signal is close-anchored; the brief fixes the open here
    and the live platform's default execution_mode is market_on_open). Marks and the exit fill
    still use the adjusted close, so day one earns the open->close move we actually bought into.
  * DELISTING IS MADE VISIBLE. peadmc/peadbt carry the last available close and exit at max_hold
    -- which already implements pituniverse's declared rule ("a position whose name delists
    mid-hold exits at the last available close"). We keep that P&L behavior BIT-FOR-BIT and only
    ADD a diagnostic: the number of trailing days a position had no fresh bar, plus an exit_reason
    of `max_hold_stale_price` once that exceeds STALE_EXIT_DAYS. Falling-knife behavior has to be
    readable in the output rather than averaged away; it must not be silently repriced.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

import numpy as np

from analytics import metrics as M
from backtest.engine import business_days

PRICE_LOOKBACK = 5
# A position with no bar DATED on the day for this many trailing business days is FLAGGED as
# delisted/halted. The threshold only labels the exit; it never changes the exit price or date.
# Set above the longest run of consecutive market holidays inside business_days() (which counts
# weekdays, holidays included), so a holiday cluster cannot masquerade as a delisting.
STALE_EXIT_DAYS = 5


@dataclass
class _Pos:
    ticker: str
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
    last_price_index: int
    delisted_ever: bool
    n_owners: int

    def unrealized_gross(self) -> float:
        return self.q * (self.last_price - self.entry_price)

    def gross_notional(self) -> float:
        return self.q * self.last_price


@dataclass
class InsiderResult:
    dates: list[str]
    equity_gross: list[float]
    equity_net: list[float]
    round_trips: list[dict]
    summary: dict = field(default_factory=dict)


class InsiderBacktester:
    """Long-only additive $ book over cluster-buy events. `md` is any provider exposing
    get_bars_asof(ticker, end_date, lookback) -> ascending bars with open/close/adj_close."""

    def __init__(self, market_data, events, adv_cost, tier_of: dict, adv_of: dict, *,
                 hold_days: int, notional_pct: float, capital: float = 100_000.0,
                 max_gross_exposure: float | None = None) -> None:
        self.md = market_data
        self.events = list(events)
        self.cost = adv_cost
        self.tier_of = tier_of
        self.adv_of = adv_of
        self.hold_days = int(hold_days)
        self.notional = float(notional_pct) * float(capital)
        self.capital = float(capital)
        self.cap_dollars = float(max_gross_exposure) * self.capital if max_gross_exposure else None

    # -- prices ---------------------------------------------------------------
    def _adj_close_asof(self, ticker: str, d) -> tuple[float | None, bool]:
        """(adjusted close as of `d`, is_fresh).

        `get_bars_asof` is an AS-OF query: once a name stops printing it keeps returning the last
        pre-delisting bar forever, so provider-emptiness can NEVER detect a delisting. Freshness
        is therefore judged on the returned BAR'S OWN DATE -- is_fresh is True only when the newest
        bar is dated `d`. The price itself is still returned and still used to mark, which is what
        keeps the P&L identical to peadmc ("marks never close on a missing price").
        """
        bars = self.md.get_bars_asof(ticker, d, PRICE_LOOKBACK)
        if not bars:
            return None, False
        last = bars[-1]
        px = last.get("adj_close")
        if px is None:
            return None, False
        px = float(px)
        if not (np.isfinite(px) and px > 0):
            return None, False
        return px, str(last.get("date"))[:10] == str(d)[:10]

    def _adj_open_on(self, ticker: str, d) -> float | None:
        """Adjusted OPEN of the bar dated exactly `d`, or None.

        EODHD serves a RAW open next to an ADJUSTED close, so the open is put on the same basis
        using that bar's OWN ratio: adj_open = open * (adj_close / close). Any missing or
        non-positive leg -> None (the caller skips and counts); nothing is back-filled.
        """
        bars = self.md.get_bars_asof(ticker, d, PRICE_LOOKBACK)
        if not bars:
            return None
        target = str(d)[:10]
        bar = next((b for b in reversed(bars) if str(b.get("date"))[:10] == target), None)
        if bar is None:
            return None  # no bar dated d -> not a trading day for this name
        o, c, ac = bar.get("open"), bar.get("close"), bar.get("adj_close")
        try:
            o, c, ac = float(o), float(c), float(ac)
        except (TypeError, ValueError):
            return None
        if not (np.isfinite(o) and np.isfinite(c) and np.isfinite(ac)) or min(o, c, ac) <= 0:
            return None
        px = o * (ac / c)
        return px if np.isfinite(px) and px > 0 else None

    # -- schedule -------------------------------------------------------------
    def _schedule(self, dates) -> tuple[dict, dict]:
        """Entry index = first trading day STRICTLY AFTER the event date."""
        entries: dict[int, list] = {}
        counts = {"entry_out_of_range": 0}
        for e in self.events:
            idx = bisect.bisect_right(dates, e.event_date)
            if idx >= len(dates) - 1:
                counts["entry_out_of_range"] += 1
                continue
            entries.setdefault(idx, []).append(e)
        return entries, counts

    # -- open / close ---------------------------------------------------------
    def _open(self, ev, i, d, price, notional):
        key = (ev.ticker, ev.event_date_iso)
        adv = self.adv_of.get(key)
        tier = self.tier_of.get(key)
        order, capped = self.cost.cap_notional(notional, adv)
        if order <= 0.0:
            return None  # no usable ADV$ -> untradeable under the cap
        return _Pos(
            ticker=ev.ticker, q=order / price, entry_index=i, entry_date=str(d),
            entry_price=price, entry_cost=self.cost.fill_cost(order, tier, adv), tier=tier,
            adv=float(adv), participation=self.cost.participation(order, adv) or 0.0,
            capped=capped, last_price=price, last_price_index=i,
            delisted_ever=bool(ev.delisted_ever), n_owners=int(ev.n_owners),
        )

    def _close(self, pos: _Pos, d, reason: str, held: int, i: int) -> dict:
        exit_notional = pos.q * pos.last_price
        exit_cost = self.cost.fill_cost(exit_notional, pos.tier, pos.adv)
        gross_pnl = pos.unrealized_gross()
        total_cost = pos.entry_cost + exit_cost
        stale_days = int(i - pos.last_price_index)
        if reason == "max_hold" and stale_days >= STALE_EXIT_DAYS:
            reason = "max_hold_stale_price"  # label only; price/date unchanged
        return {
            "ticker": pos.ticker, "side": "long", "entry_date": pos.entry_date,
            "exit_date": str(d), "hold_days": held, "entry_price": pos.entry_price,
            "exit_price": pos.last_price, "entry_notional": pos.q * pos.entry_price,
            "gross_pnl": gross_pnl, "cost": total_cost, "pnl": gross_pnl - total_cost,
            "participation": pos.participation, "capped": pos.capped, "tier": pos.tier,
            "exit_reason": reason, "stale_price_days": stale_days,
            "delisted_ever": pos.delisted_ever, "n_owners": pos.n_owners,
        }

    # -- the loop -------------------------------------------------------------
    def run(self, start, end) -> InsiderResult:
        dates = business_days(start, end)
        entries_on, sched_counts = self._schedule(dates)
        open_pos: list[_Pos] = []
        realized_gross = realized_net = 0.0
        res = InsiderResult(dates=[str(x) for x in dates], equity_gross=[], equity_net=[],
                            round_trips=[])
        skipped = {"no_entry_open_price": 0, "no_adv": 0, "gross_cap_full": 0}
        n_opened = n_capped = 0
        parts: list[float] = []

        for i, d in enumerate(dates):
            is_last = i == len(dates) - 1
            # 1) mark + exit
            still: list[_Pos] = []
            for pos in open_pos:
                px, fresh = self._adj_close_asof(pos.ticker, d)
                if px is not None:
                    pos.last_price = px
                    if fresh:
                        pos.last_price_index = i  # only a bar DATED today resets staleness
                held = i - pos.entry_index
                reason = ("end_of_backtest" if is_last
                          else ("max_hold" if held >= self.hold_days else None))
                if reason:
                    trip = self._close(pos, d, reason, held, i)
                    realized_gross += trip["gross_pnl"]
                    realized_net += trip["pnl"]
                    res.round_trips.append(trip)
                else:
                    still.append(pos)
            open_pos = still

            # 2) open (never on the last day)
            if not is_last:
                for ev in entries_on.get(i, []):
                    px = self._adj_open_on(ev.ticker, d)
                    if px is None:
                        skipped["no_entry_open_price"] += 1
                        continue
                    order_notional = self.notional
                    if self.cap_dollars is not None:
                        headroom = self.cap_dollars - sum(p.gross_notional() for p in open_pos)
                        if headroom <= 0.0:
                            skipped["gross_cap_full"] += 1
                            continue
                        order_notional = min(self.notional, headroom)
                    pos = self._open(ev, i, d, px, order_notional)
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

        res.summary = self._summarize(res, sched_counts, skipped, n_opened, n_capped, parts)
        return res

    def _summarize(self, res, sched_counts, skipped, n_opened, n_capped, parts) -> dict:
        eq_net = res.equity_net or [self.capital]
        eq_gross = res.equity_gross or [self.capital]
        pin = np.asarray(parts, dtype=float) if parts else np.asarray([], dtype=float)
        trips = res.round_trips
        stale = [t for t in trips if t["exit_reason"] == "max_hold_stale_price"]
        return {
            "n_round_trips": len(trips), "n_opened": n_opened, "n_capped": n_capped,
            "pct_capped": (100.0 * n_capped / n_opened) if n_opened else None,
            "avg_participation": float(np.mean(pin)) if pin.size else None,
            "median_participation": float(np.median(pin)) if pin.size else None,
            "max_participation": float(np.max(pin)) if pin.size else None,
            "n_stale_price_exits": len(stale),
            "stale_price_exit_note": (
                "positions whose name stopped printing bars (delisting/halt) for >= "
                f"{STALE_EXIT_DAYS} trailing days. Exit price is the LAST AVAILABLE adjusted "
                "close, exactly as peadmc/peadbt do; the label is diagnostic only."),
            "skipped": {**sched_counts, **skipped},
            "sharpe": M.sharpe(M.daily_return(eq_net)),
            "total_return": M.total_return(eq_net),
            "max_drawdown": M.max_drawdown(eq_net),
            "profit_factor": M.profit_factor(trips),
            "win_rate": M.win_rate(trips),
            "final_equity_net": float(eq_net[-1]),
            "final_equity_gross": float(eq_gross[-1]),
            "total_costs": float(sum(t["cost"] for t in trips)),
            "gross": {
                "sharpe": M.sharpe(M.daily_return(eq_gross)),
                "total_return": M.total_return(eq_gross),
                "max_drawdown": M.max_drawdown(eq_gross),
            },
            "config": {"hold_days": self.hold_days, "side": "long_only"},
        }
