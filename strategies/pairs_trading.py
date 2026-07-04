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
  1. Pull the FORMATION window of closes (~1y) via MarketDataService (Polygon).
  2. Gate on cointegration (Engle-Granger, p < 0.05) over the formation window.
  3. Estimate the hedge ratio (OLS beta) and the spread = a - beta*b.
  4. Compute the spread z-score on a shorter trailing window + the half-life.
  5. Emit a signal if |z| > z_entry, sized for confidence by |z| and half-life.

Formation window (statistical validity): cointegration must be established over
a long enough sample — a ~12-month formation period is the standard convention
(Gatev, Goetzmann & Rouwenhorst, "Pairs Trading: Performance of a Relative-Value
Arbitrage Rule", Review of Financial Studies, 2006). 60 trading days is too
short and yields spurious cointegration. The window is config-driven
(PAIRS_FORMATION_DAYS, default 252); the z-score uses a shorter recent window
(PAIRS_ZSCORE_DAYS, default 60) so entries react to recent divergence while the
relationship itself is estimated on the long window.
"""

from __future__ import annotations

import logging
import math
from typing import Literal, Optional

from config.settings import get_settings
from connectors.market_data import MarketDataService, get_market_data_service
from graph.state import PairsSignal
from risk.pairs_rules import pairs_entry_allowed

log = logging.getLogger(__name__)

# ── Universe — ~20 economically-sensible, SAME-SECTOR pairs ───────────────────
# Pairs are chosen within an industry so the two legs share common factor risk
# (the precondition for a stationary spread). Liquid US large-caps; every ticker
# is classified in risk/sectors.py so sector-exposure limits apply. See
# docs/platform/parameter_rationale.md (T3) for the selection rationale.
CANDIDATE_PAIRS: list[tuple[str, str]] = [
    # Financials
    ("GS", "MS"),  # investment banks
    ("JPM", "BAC"),  # money-center banks
    ("C", "WFC"),  # money-center banks
    ("USB", "PNC"),  # regional banks
    # Energy
    ("XOM", "CVX"),  # integrated majors
    ("COP", "EOG"),  # exploration & production
    ("SLB", "HAL"),  # oilfield services
    # Technology
    ("NVDA", "AMD"),  # semiconductors
    ("AAPL", "MSFT"),  # mega-cap tech
    ("AVGO", "QCOM"),  # semiconductors
    ("ADBE", "CRM"),  # application software
    # Consumer Staples
    ("KO", "PEP"),  # beverages
    ("PG", "CL"),  # household products
    ("WMT", "COST"),  # staples retail
    # Communication Services
    ("GOOGL", "META"),  # interactive media
    ("VZ", "T"),  # telecom
    # Health Care
    ("PFE", "MRK"),  # pharma
    ("ABBV", "BMY"),  # pharma
    # Consumer Discretionary
    ("HD", "LOW"),  # home-improvement retail
    ("MCD", "SBUX"),  # restaurants
]

# ── Risk overlay multipliers per regime ──────────────────────────────────────
REGIME_SCALE = {"risk_on": 1.0, "neutral": 0.6, "risk_off": 0.0}

# ── Quality bounds (formation window + min history are config-driven) ─────────
HALF_LIFE_MAX_DAYS = 30.0  # mean reversion slower than this is low quality
COINT_P_THRESHOLD = 0.05


def run_pairs_strategy(
    regime: Literal["risk_on", "neutral", "risk_off"],
    z_entry: Optional[float] = None,
    z_exit: float = 0.5,
    market_data: Optional[MarketDataService] = None,
    z_stop: Optional[float] = None,
) -> list[PairsSignal]:
    """
    Args:
        regime:      Macro regime from macro_regime.py — risk_off returns empty list.
        z_entry:     |z| threshold to open a (spread) position. Default (None) uses
                     the config value PAIRS_Z_ENTRY (2.0 = textbook 2σ entry).
        z_exit:      Z-score threshold to close (used by the live risk monitor, not here).
        market_data: injected data service. Defaults to the shared singleton.
        z_stop:      Risk-overlay upper bound — entries with |z| >= z_stop are
                     SKIPPED (a blown-out spread is not a clean entry). Default
                     (None) uses PAIRS_Z_STOP (3.5σ).

    Returns:
        List of PairsSignal dicts (each ready to be expanded into two legs).
    """
    scale = REGIME_SCALE[regime]
    if scale == 0.0:
        log.info("[pairs] risk_off regime — skipping all pairs signals")
        return []

    md = market_data if market_data is not None else get_market_data_service()
    settings = get_settings()
    if z_entry is None:
        z_entry = settings.pairs_z_entry
    if z_stop is None:
        z_stop = settings.pairs_z_stop
    formation_days = settings.pairs_formation_days
    zscore_days = settings.pairs_zscore_days
    min_obs = settings.pairs_min_observations
    signals: list[PairsSignal] = []

    for leg_a, leg_b in CANDIDATE_PAIRS:
        try:
            prices_a = md.get_closes(leg_a, lookback_days=formation_days)
            prices_b = md.get_closes(leg_b, lookback_days=formation_days)

            n = min(len(prices_a), len(prices_b))
            if n < min_obs:
                # Surface insufficient history LOUDLY — a short window silently
                # producing no/zero signals would hide a data-plan problem.
                log.warning(
                    "[pairs] (%s,%s) only %d closes (< %d min for a %d-day formation "
                    "window) — insufficient history; emitting no signal for this pair",
                    leg_a,
                    leg_b,
                    n,
                    min_obs,
                    formation_days,
                )
                continue
            # align lengths (defensive: providers may return different counts)
            prices_a, prices_b = prices_a[-n:], prices_b[-n:]

            if not _is_cointegrated(prices_a, prices_b, COINT_P_THRESHOLD):
                continue

            hedge_ratio, spread = _hedge_ratio_and_spread(prices_a, prices_b)
            z = _spread_zscore(spread, window=zscore_days)

            # Risk overlay: open only on a CLEAN divergence (z_entry <= |z| < z_stop).
            # A spread already blown out beyond z_stop is skipped (see risk/pairs_rules).
            if not pairs_entry_allowed(z, z_entry, z_stop):
                continue

            half_life = _half_life(spread)

            # side is the SPREAD direction; the legs are derived downstream.
            #   z < 0 → spread below mean → LONG spread  → long leg_a / short leg_b
            #   z > 0 → spread above mean → SHORT spread → short leg_a / long leg_b
            side: Literal["long", "short", "flat"] = "long" if z < 0 else "short"

            confidence = _confidence(z, half_life, scale)

            signals.append(
                PairsSignal(
                    pair=(leg_a, leg_b),
                    hedge_ratio=round(float(hedge_ratio), 4),
                    z_score=round(float(z), 3),
                    half_life=round(float(half_life), 2),
                    side=side,
                    confidence=round(float(confidence), 3),
                )
            )

        except Exception as e:
            log.warning("[pairs] Error processing (%s,%s): %s", leg_a, leg_b, e)

    log.info("[pairs] %d cointegrated signal(s) found", len(signals))
    return signals


# ── Helpers ───────────────────────────────────────────────────────────────────


def _cointegration_pvalue(a: list[float], b: list[float]) -> Optional[float]:
    """Engle-Granger cointegration p-value as a native float, or None when it
    can't be computed (degenerate input / solver failure). None means UNKNOWN —
    callers must never treat it as "broke" (no fabrication / no spurious exit)."""
    import numpy as np
    from statsmodels.tsa.stattools import coint

    try:
        _, p_value, _ = coint(np.asarray(a, dtype=float), np.asarray(b, dtype=float))
        p = float(p_value)
    except Exception:
        return None
    return p if p == p else None  # NaN → None


def _is_cointegrated(a: list[float], b: list[float], p_threshold: float = 0.05) -> bool:
    """Engle-Granger cointegration test (True ⟺ p < threshold). Delegates to
    _cointegration_pvalue so the live exits / backtest re-validation share one
    implementation; an uncomputable p-value is treated as NOT cointegrated."""
    p = _cointegration_pvalue(a, b)
    return p is not None and p < p_threshold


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


def _spread_zscore(spread, window: int | None = None) -> float:
    """Current spread distance from its mean in standard deviations, measured on
    the trailing `window` observations (the full series if window is None/larger).
    The hedge ratio is estimated on the long formation window; the z-score uses a
    shorter recent window so entries react to recent divergence."""
    import numpy as np

    s = np.asarray(spread, dtype=float)
    recent = s[-window:] if window and window < s.size else s
    sd = float(np.std(recent))
    if sd == 0.0 or not math.isfinite(sd):
        return 0.0
    return float((float(s[-1]) - float(np.mean(recent))) / sd)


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
