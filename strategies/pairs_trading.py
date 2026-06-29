"""
strategies/pairs_trading.py

Statistical-arbitrage pairs trading — true market-neutral long/short.

Idea (unchanged):
  Two historically cointegrated names move together. When their spread diverges
  far enough from its mean we bet on mean reversion — going LONG the relatively
  cheap leg and SHORT the relatively rich leg simultaneously, so the position is
  market-neutral and only the spread matters.

This module produces the *signal* (which pair, which direction, how confident,
and the hedge ratio needed to balance the two legs). Deterministic two-leg
sizing happens in agents/portfolio_agent.py. No LLM, pure Python.

Pipeline per pair:
  1. Pull last 60 days of closes via the injected MarketDataService (Polygon).
  2. Gate on cointegration (Engle-Granger, p < 0.05).
  3. Estimate the hedge ratio (OLS beta) and the spread = a - beta*b.
  4. Compute the spread z-score and its mean-reversion half-life.
  5. Emit a signal if |z| > z_entry, sized for confidence by |z| and half-life.
"""

from __future__ import annotations

import logging
import math
from typing import Literal, Optional

from connectors.market_data import MarketDataService, get_market_data_service
from graph.state import PairsSignal

log = logging.getLogger(__name__)

# ── Universe — customise as needed ───────────────────────────────────────────
CANDIDATE_PAIRS: list[tuple[str, str]] = [
    ("GS",  "MS"),
    ("JPM", "BAC"),
    ("XOM", "CVX"),
    ("NVDA","AMD"),
    ("KO",  "PEP"),
]

# ── Risk overlay multipliers per regime ──────────────────────────────────────
REGIME_SCALE = {"risk_on": 1.0, "neutral": 0.6, "risk_off": 0.0}

# ── Quality bounds ────────────────────────────────────────────────────────────
LOOKBACK_DAYS         = 60
MIN_OBSERVATIONS      = 30      # need enough history for a meaningful regression
HALF_LIFE_MAX_DAYS    = 30.0    # mean reversion slower than this is low quality
COINT_P_THRESHOLD     = 0.05


def run_pairs_strategy(
    regime: Literal["risk_on", "neutral", "risk_off"],
    z_entry: float = 1.5,
    z_exit:  float = 0.5,
    market_data: Optional[MarketDataService] = None,
) -> list[PairsSignal]:
    """
    Args:
        regime:      Macro regime from macro_regime.py — risk_off returns empty list.
        z_entry:     Z-score threshold to open a (spread) position.
        z_exit:      Z-score threshold to close (used by the live risk monitor, not here).
        market_data: injected data service. Defaults to the shared singleton.

    Returns:
        List of PairsSignal dicts (each ready to be expanded into two legs).
    """
    scale = REGIME_SCALE[regime]
    if scale == 0.0:
        log.info("[pairs] risk_off regime — skipping all pairs signals")
        return []

    md = market_data if market_data is not None else get_market_data_service()
    signals: list[PairsSignal] = []

    for leg_a, leg_b in CANDIDATE_PAIRS:
        try:
            prices_a = md.get_closes(leg_a, lookback_days=LOOKBACK_DAYS)
            prices_b = md.get_closes(leg_b, lookback_days=LOOKBACK_DAYS)

            n = min(len(prices_a), len(prices_b))
            if n < MIN_OBSERVATIONS:
                log.debug("[pairs] (%s,%s) only %d obs — skipping", leg_a, leg_b, n)
                continue
            # align lengths (defensive: providers may return different counts)
            prices_a, prices_b = prices_a[-n:], prices_b[-n:]

            if not _is_cointegrated(prices_a, prices_b, COINT_P_THRESHOLD):
                continue

            hedge_ratio, spread = _hedge_ratio_and_spread(prices_a, prices_b)
            z = _spread_zscore(spread)

            if abs(z) < z_entry:
                continue

            half_life = _half_life(spread)

            # side is the SPREAD direction; the legs are derived downstream.
            #   z < 0 → spread below mean → LONG spread  → long leg_a / short leg_b
            #   z > 0 → spread above mean → SHORT spread → short leg_a / long leg_b
            side: Literal["long", "short", "flat"] = "long" if z < 0 else "short"

            confidence = _confidence(z, half_life, scale)

            signals.append(PairsSignal(
                pair=(leg_a, leg_b),
                hedge_ratio=round(float(hedge_ratio), 4),
                z_score=round(float(z), 3),
                half_life=round(float(half_life), 2),
                side=side,
                confidence=round(float(confidence), 3),
            ))

        except Exception as e:
            log.warning("[pairs] Error processing (%s,%s): %s", leg_a, leg_b, e)

    log.info("[pairs] %d cointegrated signal(s) found", len(signals))
    return signals


# ── Helpers ───────────────────────────────────────────────────────────────────

def _is_cointegrated(a: list[float], b: list[float], p_threshold: float = 0.05) -> bool:
    """Engle-Granger cointegration test."""
    import numpy as np
    from statsmodels.tsa.stattools import coint
    _, p_value, _ = coint(np.asarray(a, dtype=float), np.asarray(b, dtype=float))
    return float(p_value) < p_threshold


def _hedge_ratio_and_spread(a: list[float], b: list[float]):
    """
    OLS hedge ratio (beta) for spread = a - beta*b, plus the spread series.

    beta is the number of units of leg_b that hedges one unit of leg_a; it is
    reported on the signal so the portfolio layer can balance the two legs.
    """
    import numpy as np
    a_arr = np.asarray(a, dtype=float)
    b_arr = np.asarray(b, dtype=float)
    beta = float(np.polyfit(b_arr, a_arr, 1)[0])
    spread = a_arr - beta * b_arr
    return beta, spread


def _spread_zscore(spread) -> float:
    """Current spread distance from its mean, in standard deviations."""
    import numpy as np
    sd = float(np.std(spread))
    if sd == 0.0 or not math.isfinite(sd):
        return 0.0
    return float((float(spread[-1]) - float(np.mean(spread))) / sd)


def _half_life(spread) -> float:
    """
    Mean-reversion half-life via an Ornstein-Uhlenbeck / AR(1) fit:
        Δspread_t = a + b * spread_{t-1} + ε   →   half_life = -ln(2) / b
    Returns 0.0 when the spread is not mean-reverting (b >= 0) or is degenerate.
    """
    import numpy as np
    s = np.asarray(spread, dtype=float)
    if len(s) < 3:
        return 0.0
    lag = s[:-1]
    delta = np.diff(s)
    try:
        b = float(np.polyfit(lag, delta, 1)[0])
    except (np.linalg.LinAlgError, ValueError):
        return 0.0
    if b >= 0 or not math.isfinite(b):
        return 0.0
    return float(-math.log(2) / b)


def _confidence(z: float, half_life: float, scale: float) -> float:
    """
    Confidence in [0, 1]: driven by how stretched the spread is (|z|), discounted
    by mean-reversion quality (a half-life that is missing or too slow halves it),
    then scaled by the regime overlay.
    """
    base = min(abs(z) / 3.0, 1.0)
    quality = 1.0 if 0.0 < half_life <= HALF_LIFE_MAX_DAYS else 0.5
    return min(base * quality * scale, 1.0)
