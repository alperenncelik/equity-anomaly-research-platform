"""peadbt/borrow_stress.py — OFFLINE borrow/capacity STRESS for the market-neutral
short-side PEAD book (docs/research/edge-research-log.md §4). The #1 unvalidated risk: the
biggest negative surprises are exactly the hard-to-borrow names, and the §4 headline
assumed a flat 50 bps. This module stresses that assumption and finds where it breaks.

NO FABRICATION: there is NO real per-name borrow feed here. Every borrow cost is a
DISCLOSED stress assumption / sensitivity — never presented as real borrow data. We
have no volume feed either, so real dollar-ADV (→ capacity, diagnostic 4) is
UNAVAILABLE; the difficulty proxy is |EPS surprise| magnitude (bigger negative
surprise → assumed harder / costlier to borrow), a STYLIZED proxy, not borrow data.

Additive: consumes a completed shorts-only PEADWalkForwardResult and reuses
peadbt.shortbook + the WF hedge helpers. Existing verdict logic / prior results are
untouched. Native floats / JSON-safe.
"""

from __future__ import annotations

from typing import Callable, Optional

from peadbt.shortbook import _pos, _seg_summary
from peadbt.walkforward import evaluate_verdict, hedged_equity, net_exposure_series

# Pre-declared flat-haircut sweep levels (bps/yr on short notional).
SWEEP_BPS = (0.0, 50.0, 100.0, 200.0, 300.0, 500.0, 750.0)

# Pre-declared STYLIZED tiered schedule keyed to |surprise| percentile of the shorted
# population (bigger surprise → harder to borrow). A disclosed assumption, NOT data.
TIER_PCTILES = (50.0, 75.0, 90.0)  # boundaries
TIER_BPS = (50.0, 150.0, 300.0, 500.0)  # bottom-50% / 50-75% / 75-90% / top-10%

# Pre-declared extreme/moderate split for the HTB tranche + bucket decomposition.
EXTREME_PCTILE = 75.0  # |surprise| ≥ 75th pctile = "extreme" (HTB); below = "moderate"


# ── pure helpers ──────────────────────────────────────────────────────────────


def percentile(values: list[float], p: float) -> Optional[float]:
    """Linear-interpolated pth percentile (p in [0,100]) of `values`. None if empty."""
    xs = sorted(float(v) for v in values)
    if not xs:
        return None
    if len(xs) == 1:
        return xs[0]
    pos = (p / 100.0) * (len(xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (pos - lo) * (xs[hi] - xs[lo])


def flat_rate(bps: float) -> Callable[[dict], float]:
    return lambda _t: float(bps)


def make_tiered_rate_fn(
    abs_surprises, pctiles=TIER_PCTILES, tier_bps=TIER_BPS
) -> Callable[[dict], float]:
    """A per-trade borrow-bps function: bucket a trade by |its surprise| against the
    percentile thresholds of the shorted population, return the tier's bps. STYLIZED,
    disclosed — not real borrow data."""
    thresholds = [percentile(list(abs_surprises), p) for p in pctiles]
    thresholds = [t for t in thresholds if t is not None]

    def fn(t: dict) -> float:
        a = abs(float(t.get("surprise") or 0.0))
        tier = sum(1 for th in thresholds if a >= th)
        return float(tier_bps[min(tier, len(tier_bps) - 1)])

    return fn


def weighted_borrow_series(dates: list[str], trips: list[dict], rate_fn: Callable[[dict], float]):
    """Daily borrow $ on live short notional, each trade at ITS own rate_fn(bps). PURE."""
    out: list[float] = []
    for d in dates:
        b = 0.0
        for t in trips:
            if t.get("side") == "short" and t["entry_date"] <= d <= t["exit_date"]:
                bps = rate_fn(t)
                b += float(t.get("entry_notional") or 0.0) * (bps / 1e4) / 252.0
        out.append(b)
    return out


def apply_daily_haircut(dates: list[str], equity: list[float], borrow: list[float]) -> list[float]:
    """Subtract borrow(prev day) from an equity curve (same convention as
    shortbook.apply_borrow_haircut, but the borrow series is precomputed per date)."""
    if not dates:
        return [float(x) for x in equity]
    out = [float(equity[0])]
    for i in range(1, len(dates)):
        incr = float(equity[i] - equity[i - 1])
        out.append(out[-1] + incr - float(borrow[i - 1]))
    return out


def _compact(summary: dict) -> dict:
    return {
        "net_sharpe": summary.get("net_sharpe"),
        "profit_factor": summary.get("profit_factor"),
        "max_drawdown": summary.get("max_drawdown"),
        "pct_positive_windows": summary.get("pct_positive_windows"),
        "net_return": summary.get("net_return"),
        "beta": summary.get("beta"),
    }


# ── market-neutral short book with an arbitrary per-trade borrow rate ─────────


def market_neutral_short(res, spy_close_fn, spy_returns_fn, capital, rate_fn, max_dd):
    """Short-only + SPY hedge (the §4 headline construction) with a per-trade borrow
    rate_fn. Returns (summary, verdict, n_trades, headline_equity)."""
    n_folds = len(res.folds)
    seg = []
    n_pos = 0
    n_trades = 0
    for fr in res.folds:
        dates, book, trips = fr.short_dates, fr.short_equity_net, fr.short_round_trips
        n_trades += len(trips)
        if len(dates) < 2:
            continue
        exp = net_exposure_series(dates, trips)
        spy_closes = [spy_close_fn(d) for d in dates]
        hedged = hedged_equity(dates, book, exp, spy_closes, capital)
        borrow = weighted_borrow_series(dates, trips, rate_fn)
        mn = apply_daily_haircut(dates, hedged, borrow)
        seg.append((dates, mn))
        n_pos += _pos(mn, capital)
    summary, _dates, eq = _seg_summary(capital, seg, n_pos, n_folds, spy_returns_fn)
    return summary, evaluate_verdict(summary, max_dd), n_trades, eq


def _crossing(rows: list[dict], key: str, target: float) -> Optional[float]:
    """The bps at which `key` first crosses `target` as bps rises (linear interp on the
    sweep). None if it never crosses within the swept range."""
    prev = None
    for r in rows:
        v = r.get(key)
        if v is not None and prev is not None and prev.get(key) is not None:
            v0, v1 = prev[key], v
            if (v0 - target) * (v1 - target) <= 0 and v0 != v1:
                b0, b1 = prev["bps"], r["bps"]
                return b0 + (v0 - target) / (v0 - v1) * (b1 - b0)
        prev = r
    return None


def flat_sweep(res, spy_close_fn, spy_returns_fn, capital, max_dd, levels=SWEEP_BPS) -> dict:
    """Diagnostic 1: net Sharpe / PF / maxDD / %pos / verdict at each flat bps level,
    plus the BREAKEVEN bps where each pre-registered bar fails."""
    rows = []
    for bps in levels:
        summ, verdict, n, _eq = market_neutral_short(
            res, spy_close_fn, spy_returns_fn, capital, flat_rate(bps), max_dd
        )
        rows.append({"bps": float(bps), "n_trades": n, "go": verdict["go"], **_compact(summ)})
    breakeven = {
        "net_sharpe_0.3": _crossing(rows, "net_sharpe", 0.3),
        "profit_factor_1.05": _crossing(rows, "profit_factor", 1.05),
        "pct_positive_60": _crossing(rows, "pct_positive_windows", 60.0),
    }
    # the binding constraint = the lowest bps at which any bar breaks
    hit = [b for b in breakeven.values() if b is not None]
    breakeven["first_bar_fails_bps"] = min(hit) if hit else None
    return {"levels": rows, "breakeven": breakeven}
