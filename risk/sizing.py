"""
risk/sizing.py

Position-sizing primitives, centralized so portfolio construction and the risk
layer agree on how a dollar notional is derived from a target weight.

The default scheme is capped equal-weight (what the portfolio agent already
did); a confidence-weighted variant is provided for callers that want to tilt
toward higher-conviction signals. Both always respect the single-position cap.
"""

from __future__ import annotations


def equal_weight(n: int, gross_cap: float, single_cap: float) -> float:
    """Per-unit target weight when splitting `gross_cap` across `n` units, never
    exceeding the single-position cap. Returns a fraction of equity."""
    if n <= 0:
        return 0.0
    return min(gross_cap / n, single_cap)


def confidence_weights(
    confidences: list[float], gross_cap: float, single_cap: float
) -> list[float]:
    """Distribute `gross_cap` across units proportionally to confidence, each
    capped at `single_cap`. Falls back to equal-weight if confidences are absent
    or sum to zero. Returns a list of per-unit weights aligned to the input."""
    n = len(confidences)
    if n == 0:
        return []
    total = sum(max(0.0, c) for c in confidences)
    if total <= 0:
        return [equal_weight(n, gross_cap, single_cap)] * n
    return [min(gross_cap * max(0.0, c) / total, single_cap) for c in confidences]


def notional(weight: float, capital_usd: float) -> float:
    """Dollar notional for a target weight, rounded to cents."""
    return round(max(0.0, weight) * capital_usd, 2)
