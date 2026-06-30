"""
backtest/signals.py — POINT-IN-TIME pairs signal replay (OFFLINE).

Mirrors strategies.pairs_trading.run_pairs_strategy EXACTLY, but fetches prices
via MarketDataService.get_closes_asof(end_date) instead of get_closes() (today),
so a simulated day D sees only data on/before D. The signal MATH is reused, not
reimplemented — the cointegration gate, hedge ratio, z-score, half-life and
confidence all come from strategies.pairs_trading. The live path is untouched.

The cointegration test is injected (DI) so engine tests can pin it deterministically
without fighting statsmodels; the default is the real Engle-Granger test.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from connectors.market_data import MarketDataService
from risk.pairs_rules import pairs_entry_allowed
from strategies.pairs_trading import (
    CANDIDATE_PAIRS,
    COINT_P_THRESHOLD,
    REGIME_SCALE,
    _confidence,
    _half_life,
    _hedge_ratio_and_spread,
    _is_cointegrated,
    _spread_zscore,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AsofSignal:
    """An entry candidate computed as-of a single date (point-in-time)."""

    pair: tuple[str, str]
    side: str  # "long" | "short" — SPREAD direction (long = long leg_a / short leg_b)
    hedge_ratio: float  # beta in spread = a - beta*b (fixed at entry)
    z_score: float
    confidence: float
    price_a: float  # last close on/before the as-of date
    price_b: float
    spread: float  # price_a - beta * price_b at the as-of date


def evaluate_pair_asof(
    md: MarketDataService,
    pair: tuple[str, str],
    end_date,
    settings,
    is_cointegrated: Optional[Callable[..., bool]] = None,
    require_cointegration: bool = True,
):
    """Compute the as-of state of one pair, or None when there isn't enough usable
    history (skipped, never guessed). Returns a dict with hedge_ratio/z/spread/
    prices. With require_cointegration=False the coint gate is skipped — used to
    re-measure an ALREADY-OPEN position's z for the exit rule."""
    coint = is_cointegrated or _is_cointegrated
    leg_a, leg_b = pair
    formation_days = settings.pairs_formation_days
    zscore_days = settings.pairs_zscore_days
    min_obs = settings.pairs_min_observations

    prices_a = md.get_closes_asof(leg_a, end_date, formation_days)
    prices_b = md.get_closes_asof(leg_b, end_date, formation_days)
    n = min(len(prices_a), len(prices_b))
    if n < min_obs:
        return None
    prices_a, prices_b = prices_a[-n:], prices_b[-n:]

    if require_cointegration and not coint(prices_a, prices_b, COINT_P_THRESHOLD):
        return None

    hedge_ratio, spread = _hedge_ratio_and_spread(prices_a, prices_b)
    z = _spread_zscore(spread, window=zscore_days)
    return {
        "hedge_ratio": float(hedge_ratio),
        "z_score": float(z),
        "spread": float(spread[-1]),
        "price_a": float(prices_a[-1]),
        "price_b": float(prices_b[-1]),
        "half_life": _half_life(spread),
    }


def generate_asof_signals(
    md: MarketDataService,
    end_date,
    settings,
    regime: str = "risk_on",
    z_entry: Optional[float] = None,
    is_cointegrated: Optional[Callable[..., bool]] = None,
    z_stop: Optional[float] = None,
) -> list[AsofSignal]:
    """All entry candidates as-of end_date (z_entry <= |z| < z_stop), over the
    FIXED CANDIDATE_PAIRS universe. Same gates/order as run_pairs_strategy."""
    scale = REGIME_SCALE[regime]
    if scale == 0.0:
        return []
    if z_entry is None:
        z_entry = settings.pairs_z_entry
    if z_stop is None:
        z_stop = settings.pairs_z_stop

    out: list[AsofSignal] = []
    for pair in CANDIDATE_PAIRS:
        try:
            st = evaluate_pair_asof(md, pair, end_date, settings, is_cointegrated)
            if st is None:
                continue
            z = st["z_score"]
            # Risk overlay: open only on a CLEAN divergence (z_entry <= |z| < z_stop);
            # a blown-out spread (|z| >= z_stop) is skipped. Same rule as the live path.
            if not pairs_entry_allowed(z, z_entry, z_stop):
                continue
            side = "long" if z < 0 else "short"
            out.append(
                AsofSignal(
                    pair=pair,
                    side=side,
                    hedge_ratio=st["hedge_ratio"],
                    z_score=z,
                    confidence=_confidence(z, st["half_life"], scale),
                    price_a=st["price_a"],
                    price_b=st["price_b"],
                    spread=st["spread"],
                )
            )
        except Exception as e:  # one bad pair never aborts the whole day
            log.warning("[backtest] (%s,%s) as-of %s: %s", pair[0], pair[1], end_date, e)
    return out
