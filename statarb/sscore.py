"""
statarb/sscore.py — the Avellaneda-Lee s-score from a residual return series.

The residual returns from the factor model are treated as increments of a residual
"price" X = cumsum(residual). Under Avellaneda-Lee, X follows an Ornstein-Uhlenbeck
(mean-reverting) process, fit here as an AR(1) on the discrete series:

    X_t = a + b · X_{t-1} + ζ_t ,   0 < b < 1  (stationary / mean-reverting)

From the fit: equilibrium mean m = a/(1-b); equilibrium std σ_eq = sqrt(Var(ζ)/(1-b²));
mean-reversion speed κ = -ln(b)·252. The s-score is the standardized distance of
the CURRENT residual level from equilibrium:

    s = (X_last - m) / σ_eq

s > 0 ⇒ residual too high ⇒ SHORT the stock (bet it reverts down); s < 0 ⇒ LONG.
A pair/stock that is NOT mean-reverting (b ∉ (0,1), degenerate variance, or too
little history) yields None — no s-score, hence no position (honest: no signal on
data that doesn't fit the model, never a fabricated one).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

TRADING_DAYS = 252


@dataclass
class OUParams:
    s_score: float
    kappa: float  # annualized mean-reversion speed
    m: float  # equilibrium mean of X
    sigma_eq: float  # equilibrium standard deviation
    b: float  # AR(1) persistence


def fit_ou(residual_series) -> Optional[OUParams]:
    """Fit the OU/AR(1) model to X = cumsum(residual_series) and return the params
    (including the s-score), or None if the residual is not usably mean-reverting."""
    e = np.asarray(residual_series, dtype=float)
    if e.size < 3 or not np.all(np.isfinite(e)):
        return None
    X = np.cumsum(e)
    x_prev, x_next = X[:-1], X[1:]

    # AR(1): x_next = b·x_prev + a. Degenerate if x_prev has no variance.
    if float(np.std(x_prev)) == 0.0:
        return None
    try:
        b, a = np.polyfit(x_prev, x_next, 1)
    except (np.linalg.LinAlgError, ValueError):
        return None
    b = float(b)
    a = float(a)
    # Require a stationary, mean-reverting fit.
    if not (0.0 < b < 1.0) or not math.isfinite(a):
        return None

    resid = x_next - (b * x_prev + a)
    var_zeta = float(np.var(resid, ddof=1)) if resid.size > 1 else 0.0
    denom = 1.0 - b * b
    if var_zeta <= 0.0 or denom <= 0.0:
        return None
    sigma_eq = math.sqrt(var_zeta / denom)
    if sigma_eq == 0.0 or not math.isfinite(sigma_eq):
        return None

    m = a / (1.0 - b)
    kappa = -math.log(b) * TRADING_DAYS
    s = (float(X[-1]) - m) / sigma_eq
    if not math.isfinite(s):
        return None
    return OUParams(s_score=float(s), kappa=float(kappa), m=float(m), sigma_eq=float(sigma_eq), b=b)


def s_score(residual_series) -> Optional[float]:
    """The Avellaneda-Lee s-score as a native float, or None when the residual is
    not usably mean-reverting (no signal)."""
    ou = fit_ou(residual_series)
    return ou.s_score if ou is not None else None
