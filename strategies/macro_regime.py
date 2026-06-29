"""
strategies/macro_regime.py

Macro Regime Switching Overlay.

Inputs (all free APIs):
  - VIX             → FRED (VIXCLS series) or Polygon
  - Yield curve     → FRED (T10Y2Y: 10Y minus 2Y spread)
  - PMI             → FRED (MANEMP or ISM via paid, fallback to last known)

Regime logic (rule-based, no LLM):
  risk_on  → VIX < 20  AND yield spread > 0  AND PMI > 50
  risk_off → VIX > 30  OR  yield spread < -0.25
  neutral  → everything else
"""

from __future__ import annotations

import logging
from typing import Literal, Optional

from connectors.market_data import MarketDataService, get_market_data_service
from graph.state import MacroRegime

log = logging.getLogger(__name__)

# ── Thresholds ────────────────────────────────────────────────────────────────
VIX_RISK_ON_MAX  = 20.0
VIX_RISK_OFF_MIN = 30.0
CURVE_RISK_OFF   = -0.25   # 10Y-2Y spread below this → risk_off
PMI_EXPANSION    = 50.0


def run_macro_regime(market_data: Optional[MarketDataService] = None) -> MacroRegime:
    """
    Fetch macro indicators and classify the current regime.
    Called once per day at 06:00 in strategies_node.

    Args:
        market_data: injected data service. Defaults to the shared singleton.

    Returns:
        MacroRegime TypedDict with regime, raw indicators, and confidence.
    """
    md = market_data if market_data is not None else get_market_data_service()

    vix    = md.get_fred_latest("VIXCLS",  fallback=20.0)
    curve  = md.get_fred_latest("T10Y2Y",  fallback=0.0)
    pmi    = md.get_fred_latest("MANEMP",  fallback=50.0)  # ISM Manufacturing PMI proxy

    regime, confidence = _classify(vix, curve, pmi)

    log.info(
        "[macro] VIX=%.1f | 10Y-2Y=%.2f | PMI=%.1f → %s (conf=%.2f)",
        vix, curve, pmi, regime, confidence,
    )

    return MacroRegime(
        regime=regime,
        vix=vix,
        yield_curve_spread=curve,
        pmi=pmi,
        confidence=confidence,
    )


def _classify(
    vix: float, curve: float, pmi: float
) -> tuple[Literal["risk_on", "risk_off", "neutral"], float]:
    """
    Rule-based regime classification.
    Returns (regime, confidence) — confidence is a simple vote fraction.
    """
    risk_on_votes = [
        vix   < VIX_RISK_ON_MAX,
        curve > 0,
        pmi   > PMI_EXPANSION,
    ]
    risk_off_triggers = [
        vix   > VIX_RISK_OFF_MIN,
        curve < CURVE_RISK_OFF,
    ]

    # Any risk_off trigger flips the regime
    if any(risk_off_triggers):
        conf = sum(risk_off_triggers) / len(risk_off_triggers)
        return "risk_off", round(conf, 2)

    score = sum(risk_on_votes) / len(risk_on_votes)

    if score >= 0.67:
        return "risk_on", round(score, 2)
    elif score <= 0.33:
        return "risk_off", round(1 - score, 2)
    else:
        return "neutral", round(0.5, 2)
