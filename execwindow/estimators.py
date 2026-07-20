"""execwindow/estimators.py -- PURE trades-only spread / volatility estimators (in bps).

We have OHLCV minute bars but NO NBBO quotes on this plan, so the spread estimators below are
TRADES-ONLY PROXIES (Corwin-Schultz high-low, Roll serial-covariance, and a raw high-low range).
They are reliable for COMPARING times of day, NOT for exact spread levels. Native floats / None
(insufficient or degenerate input -> None, never fabricated).
"""

from __future__ import annotations

import numpy as np

_CS_K = 3.0 - 2.0 * np.sqrt(2.0)  # Corwin-Schultz constant 3 - 2*sqrt(2)


def corwin_schultz_bps(highs, lows) -> float | None:
    """Corwin-Schultz (2012) high-low spread estimate in bps, averaged over consecutive bar pairs.
    Negative per-pair estimates are floored to 0 (standard convention). None if < 2 valid bars."""
    h = np.asarray(highs, dtype=float)
    lo = np.asarray(lows, dtype=float)
    n = len(h)
    if n < 2 or len(lo) != n:
        return None
    spreads = []
    for i in range(n - 1):
        h0, l0, h1, l1 = h[i], lo[i], h[i + 1], lo[i + 1]
        if not (np.isfinite(h0) and np.isfinite(l0) and np.isfinite(h1) and np.isfinite(l1)):
            continue
        if h0 <= 0 or l0 <= 0 or h1 <= 0 or l1 <= 0:
            continue
        beta = np.log(h0 / l0) ** 2 + np.log(h1 / l1) ** 2
        gamma = np.log(max(h0, h1) / min(l0, l1)) ** 2
        alpha = (np.sqrt(2.0 * beta) - np.sqrt(beta)) / _CS_K - np.sqrt(gamma / _CS_K)
        s = 2.0 * (np.exp(alpha) - 1.0) / (1.0 + np.exp(alpha))
        spreads.append(max(s, 0.0))
    if not spreads:
        return None
    return float(np.mean(spreads) * 1e4)


def roll_spread_bps(closes) -> float | None:
    """Roll (1984) implied spread from the first-order serial covariance of price changes, in bps of
    the mean price: spread = 2*sqrt(-cov(dP_t, dP_{t-1})). None if < 3 bars or cov >= 0 (Roll is
    undefined when price changes are positively autocorrelated)."""
    c = np.asarray(closes, dtype=float)
    c = c[np.isfinite(c)]
    if len(c) < 3:
        return None
    dp = np.diff(c)
    if len(dp) < 2 or np.std(dp) == 0.0:
        return None
    cov = float(np.cov(dp[:-1], dp[1:])[0, 1])  # first-order autocovariance of price changes
    if cov >= 0.0:
        return None
    mid = float(np.mean(c))
    if mid <= 0.0:
        return None
    return float(2.0 * np.sqrt(-cov) / mid * 1e4)


def hl_range_bps(highs, lows, closes) -> float | None:
    """Mean per-minute relative high-low range in bps: mean((H - L) / mid) where mid = (H + L)/2.
    A simple, robust liquidity/vol proxy. None if no valid bars."""
    h = np.asarray(highs, dtype=float)
    lo = np.asarray(lows, dtype=float)
    if len(h) == 0 or len(lo) != len(h):
        return None
    mid = (h + lo) / 2.0
    ok = np.isfinite(h) & np.isfinite(lo) & (mid > 0) & (h >= lo)
    if not ok.any():
        return None
    return float(np.mean((h[ok] - lo[ok]) / mid[ok]) * 1e4)


def realized_vol_bps(closes) -> float | None:
    """Per-minute realized volatility: std of minute log returns, in bps. None if < 2 valid closes."""
    c = np.asarray(closes, dtype=float)
    c = c[np.isfinite(c) & (c > 0)]
    if len(c) < 2:
        return None
    rets = np.diff(np.log(c))
    if len(rets) < 1:
        return None
    return float(np.std(rets) * 1e4)
