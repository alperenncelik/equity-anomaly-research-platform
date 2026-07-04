"""lowvol/signal.py -- PURE realized-volatility scoring for C1 / H1b.

PRIMARY signal (the only one in the grid): TOTAL realized volatility -- annualized std-dev of
a name's trailing daily total-return returns. Lower vol = the LONG side.

Reported-only diagnostics (never selected on; run once at PRIMARY_COMBO in the walk-forward):
  * IDIOSYNCRATIC vol -- std-dev of the residuals from an OLS of the name on [1, market,
    ex-self equal-weight same-sector index] (reuses resmom.signal.sector_index_ex_self); std is
    translation-invariant so the intercept treatment is irrelevant to a vol.
  * Vasicek-SHRUNK beta -- for the section-8 beta-scaled comparison diagnostic only.

Honesty: a name with fewer than MIN_OBS_FRAC usable rows is NaN (excluded, never guessed); a
degenerate (zero/non-finite) std is NaN. Native numpy in / numpy out; no IO, no settings.
"""

from __future__ import annotations

import numpy as np

from analytics import metrics as M
from lowvol.params import MIN_OBS_FRAC
from resmom.signal import sector_index_ex_self

_STD_EPS = 1e-12
_ANN = float(np.sqrt(M.TRADING_DAYS))


def realized_vol_scores(
    returns_window: np.ndarray, min_obs_frac: float = MIN_OBS_FRAC
) -> np.ndarray:
    """(N,) annualized TOTAL realized volatility per column; NaN if < min_obs_frac finite rows
    or degenerate. This is the PRIMARY sort variable (lower = long side)."""
    R = np.asarray(returns_window, dtype=float)
    if R.ndim != 2:
        raise ValueError("returns_window must be (T, N)")
    T, N = R.shape
    out = np.full(N, np.nan, dtype=float)
    min_obs = max(2, int(np.ceil(min_obs_frac * T)))
    for j in range(N):
        rj = R[:, j]
        ok = np.isfinite(rj)
        if int(ok.sum()) < min_obs:
            continue
        s = float(np.std(rj[ok], ddof=1))
        if not np.isfinite(s) or s <= _STD_EPS:
            continue
        out[j] = s * _ANN
    return out


def idiosyncratic_vol_scores(
    returns_window: np.ndarray,
    market_window: np.ndarray,
    sector_labels: list[str | None],
    min_obs_frac: float = MIN_OBS_FRAC,
) -> np.ndarray:
    """(N,) annualized IDIOSYNCRATIC volatility (residual std after market + ex-self sector).
    REPORTED-ONLY diagnostic sort; NaN where insufficient obs / degenerate."""
    R = np.asarray(returns_window, dtype=float)
    m = np.asarray(market_window, dtype=float).reshape(-1)
    if R.ndim != 2 or m.shape[0] != R.shape[0]:
        raise ValueError("returns_window (T, N) with market_window length T")
    T, N = R.shape
    out = np.full(N, np.nan, dtype=float)
    mkt_ok = np.isfinite(m)
    n_mkt = int(mkt_ok.sum())
    if n_mkt < 4:
        return out
    min_obs = max(4, int(np.ceil(min_obs_frac * n_mkt)))
    sec = sector_index_ex_self(R, sector_labels)
    for j in range(N):
        rj = R[:, j]
        ok = mkt_ok & np.isfinite(rj) & np.isfinite(sec[:, j])
        n = int(ok.sum())
        if n < min_obs:
            continue
        X = np.column_stack([np.ones(n), m[ok], sec[ok, j]])
        coef, *_ = np.linalg.lstsq(X, rj[ok], rcond=None)
        resid = rj[ok] - (coef[0] + coef[1] * m[ok] + coef[2] * sec[ok, j])
        s = float(np.std(resid, ddof=1))
        if not np.isfinite(s) or s <= _STD_EPS:
            continue
        out[j] = s * _ANN
    return out


def shrunk_betas(
    returns_window: np.ndarray,
    market_window: np.ndarray,
    shrink: float = 0.6,
    min_obs_frac: float = MIN_OBS_FRAC,
) -> np.ndarray:
    """(N,) Vasicek-shrunk beta vs market: beta* = shrink*beta_hat + (1-shrink)*1.0. For the
    beta-scaled section-8 comparison diagnostic ONLY. NaN where degenerate."""
    R = np.asarray(returns_window, dtype=float)
    m = np.asarray(market_window, dtype=float).reshape(-1)
    T, N = R.shape
    out = np.full(N, np.nan, dtype=float)
    mkt_ok = np.isfinite(m)
    if int(mkt_ok.sum()) < 4:
        return out
    min_obs = max(4, int(np.ceil(min_obs_frac * int(mkt_ok.sum()))))
    for j in range(N):
        rj = R[:, j]
        ok = mkt_ok & np.isfinite(rj)
        if int(ok.sum()) < min_obs:
            continue
        var = float(np.var(m[ok], ddof=1))
        if var <= 0.0:
            continue
        beta_hat = float(np.cov(rj[ok], m[ok], ddof=1)[0, 1]) / var
        out[j] = shrink * beta_hat + (1.0 - shrink) * 1.0
    return out
