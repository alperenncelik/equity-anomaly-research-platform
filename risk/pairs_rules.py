"""
risk/pairs_rules.py — PURE pairs risk-overlay decisions (single source of truth).

The SAME functions drive the live exits (risk/position_manager.py) and the
offline backtest (backtest/engine.py), so the two can never drift. No IO, no
strategy/connector imports — just the decision given numbers in. Native floats /
JSON-safe; a None/unknown input NEVER forces an action (we don't trade, or close,
on missing data).
"""

from __future__ import annotations

from typing import Optional


def pairs_entry_allowed(z: Optional[float], z_entry: float, z_stop: float) -> bool:
    """Open only on a CLEAN divergence: z_entry <= |z| < z_stop. A spread already
    blown out beyond z_stop is not a clean mean-reversion setup → skip it. Unknown
    z (None) → no entry."""
    if z is None:
        return False
    az = abs(float(z))
    return z_entry <= az < z_stop


def pairs_exit_reason(
    *,
    z: Optional[float],
    coint_p: Optional[float],
    hold_days: Optional[int],
    z_exit: float,
    z_stop: float,
    coint_threshold: float,
    max_hold: Optional[int],
) -> Optional[str]:
    """Exit decision for an OPEN pairs position, or None to stay open. Priority:

      1. "stop_loss"           — |z| >= z_stop   (spread diverging, not reverting)
      2. "cointegration_break" — coint_p > coint_threshold (pair stopped being a pair)
      3. "mean_reversion"      — |z| <= z_exit    (profit realization)
      4. "max_hold"            — hold_days >= max_hold (safety cap)

    stop_loss / cointegration_break are checked BEFORE max_hold. A None z skips the
    z-based rules; a None coint_p skips the cointegration rule; a None hold_days or
    max_hold skips the hold cap — so missing data never forces a spurious exit."""
    if z is not None and abs(float(z)) >= z_stop:
        return "stop_loss"
    if coint_p is not None and float(coint_p) > coint_threshold:
        return "cointegration_break"
    if z is not None and abs(float(z)) <= z_exit:
        return "mean_reversion"
    if hold_days is not None and max_hold is not None and int(hold_days) >= max_hold:
        return "max_hold"
    return None
