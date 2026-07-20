"""microlite/signals.py -- PURE daily-OHLCV microstructure-lite signal math.

Three signals, each with a PRE-DECLARED direction encoded so that a HIGH score is always the LONG
top quintile (the engine longs the top-score quintile / shorts the bottom). The sign is baked
into the score functions and MUST NOT be flipped (guarded by a test):

  a. OVERNIGHT TENDENCY -- score = trailing mean of overnight returns; LONG high-overnight.
     overnight_t = adj_open_t / adj_close_{t-1} - 1 ; intraday_t = adj_close_t / adj_open_t - 1.
  b. SHORT-TERM REVERSAL -- score = -(past 5-day return); LONG losers, SHORT winners.
  c. AMIHUD ILLIQUIDITY -- score = mean(|daily return| / dollar volume); LONG illiquid, SHORT
     liquid. Window rows with zero/missing dollar volume are REJECTED (never divided by).

No IO, no network; native floats / None (missing input -> None, never fabricated).
"""

from __future__ import annotations

import math
from typing import Optional

# PRE-DECLARED directions (documentation + the constants a test asserts against).
OVERNIGHT_LONG = "high-overnight"
REVERSAL_LONG = "losers"
AMIHUD_LONG = "illiquid"

OVERNIGHT_LOOKBACK = 21
AMIHUD_LOOKBACK = 21
REVERSAL_LAG = 5
MIN_WINDOW_OBS = 15  # min non-missing rows in a trailing window to score


def _num(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    return f if math.isfinite(f) else None


def overnight_return(adj_open, adj_close_prev) -> Optional[float]:
    """overnight_t = adj_open_t / adj_close_{t-1} - 1. None if either is missing/non-positive."""
    o = _num(adj_open)
    c = _num(adj_close_prev)
    if o is None or c is None or c <= 0.0:
        return None
    return float(o / c - 1.0)


def intraday_return(adj_close, adj_open) -> Optional[float]:
    """intraday_t = adj_close_t / adj_open_t - 1 (the diagnostic complement of overnight)."""
    c = _num(adj_close)
    o = _num(adj_open)
    if c is None or o is None or o <= 0.0:
        return None
    return float(c / o - 1.0)


def overnight_score(overnight_series, min_obs: int = MIN_WINDOW_OBS) -> Optional[float]:
    """Trailing mean overnight return. HIGH -> LONG. None if fewer than `min_obs` finite rows."""
    vals = [v for v in (_num(x) for x in overnight_series) if v is not None]
    if len(vals) < min_obs:
        return None
    return float(sum(vals) / len(vals))


def reversal_score(adj_close_now, adj_close_prior) -> Optional[float]:
    """-(past return) so a bigger LOSER gets a HIGHER score -> LONG losers, SHORT winners."""
    n = _num(adj_close_now)
    p = _num(adj_close_prior)
    if n is None or p is None or p <= 0.0:
        return None
    return float(-(n / p - 1.0))


def amihud_score(abs_returns, dollar_vols, min_obs: int = MIN_WINDOW_OBS) -> Optional[float]:
    """mean(|daily return| / dollar volume) over the window. HIGH (illiquid) -> LONG. Rows with a
    zero/missing dollar volume are REJECTED (never divided by); None if too few valid rows."""
    ratios = []
    for r, dv in zip(abs_returns, dollar_vols):
        rr = _num(r)
        v = _num(dv)
        if rr is None or v is None or v <= 0.0:
            continue
        ratios.append(abs(rr) / v)
    if len(ratios) < min_obs:
        return None
    return float(sum(ratios) / len(ratios))
