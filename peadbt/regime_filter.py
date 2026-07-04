"""peadbt/regime_filter.py — OFFLINE test of ONE pre-registered risk-off filter on the
market-neutral short-side PEAD book (docs/research/edge-research-log.md §7). §6 found the book is
bull-conditional (lost in the 2022 bear, Sharpe −1.58; below SPY 200-MA, −0.58). The
filter: STAND DOWN (go flat — no short, no hedge) when SPY is below its N-day MA.

INTELLECTUAL HONESTY (enforced here):
 * The filter is MOTIVATED by the single in-sample 2022 bear we already saw the book lose
   in → improving the full-sample number by removing exactly those days is ~IN-SAMPLE BY
   CONSTRUCTION. This is a documented hypothesis, NOT validation.
 * The N-day window is PRE-DECLARED (200 primary); we ALSO report 150 and 250 as an
   anti-cherry-pick check and do NOT select the best.
 * The filter is defined on SPY STATE ONLY (not the book's P&L) — a mild defense; but the
   DECISION to add it is outcome-motivated. Point-in-time MA (state at d−1 governs day d;
   no look-ahead). Regime switches pay a disclosed transaction cost.

Two honesty instruments accompany every window:
 * ACTIVITY / SELECTIVITY — fraction of calendar days and of entries removed, plus
   activity-normalized metrics (Sharpe on ACTIVE days only): is any gain genuine risk
   reduction, or just trading far less?
 * STAND-ASIDE CONTROL — the identical mask applied to passive long-SPY (generic "be out
   in down-trends"): how much of the effect is generic market-timing vs strategy-specific?

Pure + network-free; reuses peadbt.regime metrics. Native floats / JSON-safe.
"""

from __future__ import annotations

from typing import Callable, Optional

from analytics import metrics as M
from peadbt.regime import (
    _max_drawdown_from_returns,
    _returns_profit_factor,
    pct_positive_months,
)

# Pre-declared MA windows (200 = the primary; 150/250 are the anti-cherry-pick check).
MA_WINDOWS = (200, 150, 250)
DEFAULT_SWITCH_SLIPPAGE_BPS = 5.0  # per side of the book turned over on a regime switch


def spy_below_ma_state(
    dates: list[str], spy_asof_fn: Callable[[str, int], list], ma_window: int
) -> dict:
    """Point-in-time SPY vs its `ma_window`-day MA per date: 'below' / 'above' / None
    (insufficient history → None, reported not guessed). spy_asof_fn(date, lookback) →
    trailing closes ≤ date."""
    out: dict[str, Optional[str]] = {}
    for d in dates:
        c = [float(x) for x in spy_asof_fn(d, ma_window + 5)]
        if len(c) < ma_window:
            out[d] = None
        else:
            ma = sum(c[-ma_window:]) / ma_window
            out[d] = "below" if c[-1] < ma else "above"
    return out


def active_mask(dates: list[str], state: dict) -> dict:
    """Active (hold the book) on day d unless the governing SPY state is 'below'. The
    state at d−1 governs day d (no look-ahead); day 0 uses its own state. Unknown state
    (None) → active (the filter cannot fire without a signal — reported)."""
    out: dict[str, bool] = {}
    for i, d in enumerate(dates):
        s = state.get(dates[i - 1]) if i > 0 else state.get(d)
        out[d] = s != "below"
    return out


def switch_cost_series(
    dates, active, gross_short, net_exposure, slippage_bps, capital
) -> list[float]:
    """Per-date transaction cost (in RETURN units) charged when the active state FLIPS —
    the book is fully unwound (stand-down) or re-established (re-entry). Turned-over
    notional = gross short + |SPY-hedge notional| (≈ |net exposure|). PURE; disclosed."""
    slip = float(slippage_bps) / 1e4
    n = len(dates)
    cost = [0.0] * n
    for i in range(1, n):
        if active[dates[i]] != active[dates[i - 1]]:
            j = i - 1 if (active[dates[i - 1]] and not active[dates[i]]) else i  # unwind vs enter
            turned = abs(float(gross_short[j])) + abs(float(net_exposure[j]))
            cost[i] = slip * turned / float(capital) if capital else 0.0
    return cost


def apply_filter(returns, dates, active, switch_costs) -> list[float]:
    """Filtered daily returns: the book's return on active days, 0 on stand-down days,
    minus the switch cost on transition days. PURE."""
    out = []
    for i, d in enumerate(dates):
        r = float(returns[i]) if active[d] else 0.0
        out.append(r - float(switch_costs[i]))
    return out


def masked(returns, dates, active) -> list[float]:
    """A passive series subjected to the IDENTICAL stand-aside mask (no switch cost) —
    used for the stand-aside control (e.g. long-SPY masked)."""
    return [float(returns[i]) if active[d] else 0.0 for i, d in enumerate(dates)]


def active_only(returns, dates, active) -> list[float]:
    """The book's returns on ACTIVE days only (no flat-day zeros) — activity-normalized."""
    return [float(returns[i]) for i, d in enumerate(dates) if active[d]]


def _total_return(returns) -> Optional[float]:
    if not returns:
        return None
    eq = 1.0
    for r in returns:
        eq *= 1.0 + float(r)
    return float(eq - 1.0)


def summarize(returns, dates) -> dict:
    """net Sharpe / PF(daily) / maxDD / %positive-months / total return / mean-daily / n."""
    r = [float(x) for x in returns]
    n = len(r)
    if n == 0:
        return {
            "n_days": 0,
            "net_sharpe": None,
            "profit_factor": None,
            "max_drawdown": None,
            "pct_positive_months": None,
            "total_return": None,
            "mean_daily": None,
        }
    pm, _ = pct_positive_months(r, dates)
    return {
        "n_days": n,
        "net_sharpe": M.sharpe(r),
        "profit_factor": _returns_profit_factor(r),
        "max_drawdown": _max_drawdown_from_returns(r),
        "pct_positive_months": pm,
        "total_return": _total_return(r),
        "mean_daily": float(sum(r) / n),
    }


def activity_stats(dates, active, round_trips) -> dict:
    """Fraction of CALENDAR DAYS removed and of ENTRIES (trading opportunities) removed
    by the filter, plus switch count. An entry is removed if its entry_date is a
    stand-down day."""
    n = len(dates)
    n_flat = sum(1 for d in dates if not active[d])
    n_switch = sum(1 for i in range(1, n) if active[dates[i]] != active[dates[i - 1]])
    active_set = {d for d in dates if active.get(d)}
    date_set = set(dates)
    entries = [t for t in round_trips if t.get("entry_date") in date_set]
    removed_entries = sum(1 for t in entries if t.get("entry_date") not in active_set)
    return {
        "n_days": n,
        "n_active_days": n - n_flat,
        "frac_days_removed": float(n_flat / n) if n else None,
        "n_entries": len(entries),
        "frac_entries_removed": float(removed_entries / len(entries)) if entries else None,
        "n_switches": n_switch,
    }
