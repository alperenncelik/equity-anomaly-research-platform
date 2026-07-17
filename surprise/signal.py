"""surprise/signal.py -- PURE reduced multi-metric earnings-surprise arithmetic.

  SUGP (gross-profit surprise): (GP_q - E[GP_q]) / size, where E is a seasonal-random-walk-
    with-drift expectation from >= min_prior prior reported quarters:
        E[GP_q] = GP_{q-4} + drift,  drift = mean of the year-over-year seasonal diffs.
    Scaled by a size proxy (total assets); cross-sectional z-scoring is applied downstream.
  SURGE (revenue surprise): (revenue_actual - revenue_consensus) / size; z-scored downstream.
    ONLY computable where a revenue consensus exists (EODHD provides none -> ~never).
  Composite: weighted average of the AVAILABLE z-scored components (SUGP always; SURGE where
    present). A missing component is skipped, not zero-filled.

No IO, no network; native floats / None (missing input -> None, never fabricated).
"""

from __future__ import annotations

import math
from typing import Optional

DEFAULT_MIN_PRIOR = 8  # prior reported quarters required for the SRWD expectation


def _num(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    return f if math.isfinite(f) else None


def gross_profit_surprise(gp_history, size, min_prior: int = DEFAULT_MIN_PRIOR) -> Optional[float]:
    """SUGP raw (pre-z-score). `gp_history` is the ascending gross_profit series with the
    NEWLY-REPORTED quarter q LAST and its priors before it. Requires >= min_prior prior
    quarters (so GP_{q-4} and enough for a drift), all present, and a positive size. Returns
    (GP_q - (GP_{q-4} + drift)) / size, or None when uncomputable."""
    s = _num(size)
    if s is None or s <= 0.0:
        return None
    if gp_history is None or len(gp_history) < min_prior + 1:
        return None
    actual = _num(gp_history[-1])
    prior = [_num(v) for v in gp_history[:-1]]
    if actual is None or len(prior) < min_prior:
        return None
    if any(v is None for v in prior[-min_prior:]):
        return None  # a required recent prior is missing -> not computable (never zero-filled)
    seasonal = prior[-4]  # GP_{q-4}
    diffs = [
        prior[k] - prior[k - 4]
        for k in range(4, len(prior))
        if prior[k] is not None and prior[k - 4] is not None
    ]
    drift = sum(diffs) / len(diffs) if diffs else 0.0
    expected = seasonal + drift
    return float((actual - expected) / s)


def revenue_surprise(actual_revenue, consensus_revenue, size) -> Optional[float]:
    """SURGE raw (pre-z-score): (actual - consensus) / size. None when the actual, the
    consensus, or a positive size is missing (EODHD has no revenue consensus -> ~always None)."""
    a = _num(actual_revenue)
    c = _num(consensus_revenue)
    s = _num(size)
    if a is None or c is None or s is None or s <= 0.0:
        return None
    return float((a - c) / s)


def composite(sugp_z, surge_z, w_sugp: float = 0.5, w_surge: float = 0.5) -> Optional[float]:
    """Weighted average of the AVAILABLE z-scored components. None only when NEITHER is
    present. A missing component is dropped (not zero-filled), so a SUGP-only event scores on
    SUGP alone."""
    parts = []
    if sugp_z is not None and math.isfinite(float(sugp_z)):
        parts.append((float(w_sugp), float(sugp_z)))
    if surge_z is not None and math.isfinite(float(surge_z)):
        parts.append((float(w_surge), float(surge_z)))
    if not parts:
        return None
    wsum = sum(w for w, _ in parts)
    if wsum == 0.0:
        return None
    return float(sum(w * v for w, v in parts) / wsum)
