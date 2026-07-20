"""microlite/stress.py -- PURE helpers for the EXPLORATORY overnight-signal stress test.

Off-ledger. Reuses the microlite engine/panel unchanged; adds only (a) a FLAT-bps cost override for
the cost-sensitivity / breakeven grid (the real ADVCostModel charges an essentially constant
~15 bps, so a flat N-bps model is the interpretable knob for "how much cost can the edge absorb"),
(b) two simple proxy scorers (low-volatility and small-vs-large by dollar volume) used only to
correlation-check the overnight book for a size/vol tilt, and (c) leg-characteristic + breakeven
computations. No IO, no network; native floats / None (market cap is unavailable from OHLCV -> None,
never fabricated). The overnight signal definition and its pre-declared direction are NOT touched.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from microlite.signals import MIN_WINDOW_OBS


@dataclass(frozen=True)
class FlatBpsCostModel:
    """Cost override: charge EXACTLY `bps` of traded notional per fill, independent of ADV/impact.
    Duck-typed to ADVCostModel.fill_cost(order_notional, tier, adv_dollars). Documented in output as
    the explicit cost multiplier used for the breakeven curve; baseline (~15 bps) approximates the
    real model, higher points ask how much execution cost the edge can absorb before net Sharpe <= 0.
    """

    bps: float

    def fill_cost(self, order_notional: float, tier=None, adv_dollars=None) -> float:
        return abs(float(order_notional)) * float(self.bps) / 1e4


# ── proxy scorers for the characteristic check (HIGH score = LONG top quintile, same as overnight) ──
def lowvol_scorer(lookback: int = 21, min_obs: int = MIN_WINDOW_OBS):
    """score = -(trailing realized vol) so LOW-vol names score HIGH -> a low-minus-high-vol book."""

    def score(panel, t):
        lo = max(0, t - lookback + 1)
        out = {}
        for j, tk in enumerate(panel.tickers):
            if tk == panel.market_ticker:
                continue
            win = panel.daily_ret[lo : t + 1, j]
            win = win[np.isfinite(win)]
            if win.size >= min_obs:
                out[tk] = -float(np.std(win))
        return out

    return score


def size_scorer(lookback: int = 21, min_obs: int = MIN_WINDOW_OBS):
    """score = -(trailing median dollar volume) so SMALL (thin) names score HIGH -> small-minus-large."""

    def score(panel, t):
        lo = max(0, t - lookback + 1)
        out = {}
        for j, tk in enumerate(panel.tickers):
            if tk == panel.market_ticker:
                continue
            win = panel.dollar_vol[lo : t + 1, j]
            win = win[np.isfinite(win)]
            if win.size >= min_obs:
                out[tk] = -float(np.median(win))
        return out

    return score


def _median_or_none(vals):
    vals = [v for v in vals if v is not None and np.isfinite(v)]
    return float(np.median(vals)) if vals else None


def leg_characteristics(panel, holdings: list, lookback: int = 21) -> dict:
    """Median dollar volume / price / trailing-`lookback` realized vol of the LONG vs SHORT legs,
    pooled over every (name, rebalance) holding. Market cap is UNAVAILABLE (shares outstanding are
    not in the OHLCV panel) and reported as None -- never fabricated."""
    col = {tk: j for j, tk in enumerate(panel.tickers)}
    row = {d: i for i, d in enumerate(panel.dates)}
    acc = {leg: {"dollar_vol": [], "price": [], "realized_vol": []} for leg in ("long", "short")}
    for h in holdings:
        t = row.get(h["date"])
        if t is None:
            continue
        lo = max(0, t - lookback + 1)
        for leg, names in (("long", h.get("longs", [])), ("short", h.get("shorts", []))):
            for tk in names:
                j = col.get(tk)
                if j is None:
                    continue
                dv = panel.dollar_vol[lo : t + 1, j]
                dv = dv[np.isfinite(dv)]
                rv = panel.daily_ret[lo : t + 1, j]
                rv = rv[np.isfinite(rv)]
                px = panel.adj_close[t, j]
                if dv.size:
                    acc[leg]["dollar_vol"].append(float(np.median(dv)))
                if np.isfinite(px):
                    acc[leg]["price"].append(float(px))
                if rv.size >= 2:
                    acc[leg]["realized_vol"].append(float(np.std(rv)))

    def summarize(d):
        return {
            "median_dollar_volume": _median_or_none(d["dollar_vol"]),
            "median_price": _median_or_none(d["price"]),
            "median_realized_vol": _median_or_none(d["realized_vol"]),
            "median_market_cap": None,  # unavailable: shares outstanding not in the OHLCV panel
            "n_leg_observations": len(d["price"]),
        }

    return {"long": summarize(acc["long"]), "short": summarize(acc["short"])}


def breakeven_cost_bps(bps_list: list, sharpe_list: list):
    """Linear-interpolate the cost (bps) at which net Sharpe crosses from >= 0 to < 0 along the grid.
    None if net Sharpe never crosses (stays positive past the grid, or is already negative below the
    cheapest point) -- the caller phrases those from the grid endpoints."""
    pts = sorted((float(b), float(s)) for b, s in zip(bps_list, sharpe_list) if s is not None)
    for (b0, s0), (b1, s1) in zip(pts, pts[1:]):
        if s0 >= 0.0 > s1:
            return float(b0 + (b1 - b0) * (s0 / (s0 - s1))) if s0 != s1 else float(b0)
    return None
