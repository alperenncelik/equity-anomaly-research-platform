"""
strategies/macro_regime.py

Macro Regime Switching Overlay.

Inputs (FRED):
  - VIX             → VIXCLS
  - Yield curve     → T10Y2Y (10Y minus 2Y spread)
  - Growth          → CFNAIMA3 (Chicago Fed National Activity Index, 3-month MA)

Growth signal — correctness fix (was a dead vote):
  The old code pulled MANEMP (Manufacturing EMPLOYEES, a level ~12.6M) and
  compared it to 50, so "PMI > 50" was ALWAYS true and contributed nothing.
  ISM/NAPM PMI series have been removed from FRED (verified live: HTTP 400
  "series does not exist"), so a 0–100 PMI is not available on this data plan.
  We use CFNAIMA3 instead: a mean-ZERO national activity index where a value
  > 0 means above-trend growth. The economically-correct expansion test is
  therefore `growth > 0` (configurable). Source: Federal Reserve Bank of
  Chicago, CFNAI (https://www.chicagofed.org/research/data/cfnai/current-data).

Regime logic (rule-based, no LLM):
  risk_on  → VIX < 20  AND yield spread > 0  AND growth > 0
  risk_off → VIX > 30  OR  yield spread < -0.25
  neutral  → everything else
"""

from __future__ import annotations

import logging
from typing import Literal, Optional

from config.settings import get_settings
from connectors.market_data import MarketDataService, get_market_data_service
from graph.state import MacroRegime

log = logging.getLogger(__name__)

# ── Thresholds ────────────────────────────────────────────────────────────────
# VIX/curve thresholds are unchanged (standard risk-regime conventions). The
# growth series + cutoff are config-driven (see config.settings.macro_*).
VIX_RISK_ON_MAX = 20.0
VIX_RISK_OFF_MIN = 30.0
CURVE_RISK_OFF = -0.25  # 10Y-2Y spread below this → risk_off


def run_macro_regime(market_data: Optional[MarketDataService] = None) -> MacroRegime:
    """
    Fetch macro indicators and classify the current regime.
    Called once per day at 06:00 in strategies_node.
    """
    md = market_data if market_data is not None else get_market_data_service()
    settings = get_settings()

    vix = md.get_fred_latest("VIXCLS", fallback=20.0)
    curve = md.get_fred_latest("T10Y2Y", fallback=0.0)
    # Growth: mean-zero index; fallback 0.0 = "at trend" → no expansion vote.
    growth = md.get_fred_latest(settings.macro_growth_series, fallback=0.0)

    regime, confidence = _classify(vix, curve, growth, settings.macro_growth_cutoff)

    log.info(
        "[macro] VIX=%.1f | 10Y-2Y=%.2f | growth(%s)=%.2f → %s (conf=%.2f)",
        vix,
        curve,
        settings.macro_growth_series,
        growth,
        regime,
        confidence,
    )

    return MacroRegime(
        regime=regime,
        vix=float(vix),
        yield_curve_spread=float(curve),
        growth=float(growth),
        confidence=float(confidence),
    )


def _classify(
    vix: float, curve: float, growth: float, growth_cutoff: float = 0.0
) -> tuple[Literal["risk_on", "risk_off", "neutral"], float]:
    """
    Rule-based regime classification.
    Returns (regime, confidence) — confidence is a simple vote fraction.
    """
    risk_on_votes = [
        vix < VIX_RISK_ON_MAX,
        curve > 0,
        growth > growth_cutoff,  # above-trend growth (CFNAIMA3 > 0)
    ]
    risk_off_triggers = [
        vix > VIX_RISK_OFF_MIN,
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
