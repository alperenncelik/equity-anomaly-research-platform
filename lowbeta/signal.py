"""lowbeta/signal.py — PURE beta estimation for the BAB book.

beta_hat_i = cov(r_i, r_mkt) / var(r_mkt) over a trailing window of daily
returns, computed pairwise on the rows where BOTH series are non-NaN; a name
without enough joint observations is excluded (NaN), never guessed. Shrinkage
beta* = W * beta_hat + (1-W) * 1.0 (Vasicek/Frazzini-Pedersen style) tempers
estimation noise. Native numpy in, native numpy out; no IO, no settings.
"""

from __future__ import annotations

import numpy as np

from lowbeta.params import BETA_SHRINK_W, MIN_OBS_FRAC


def shrunk_betas(
    returns_window: np.ndarray,
    market_window: np.ndarray,
    shrink_w: float = BETA_SHRINK_W,
    min_obs_frac: float = MIN_OBS_FRAC,
) -> np.ndarray:
    """Per-column shrunk betas.

    returns_window: (T, N) daily returns (NaN = missing).
    market_window:  (T,)  market daily returns (NaN = missing).
    Returns (N,) float array; NaN where a name has fewer than
    min_obs_frac * (valid market rows) joint observations, or where the
    market variance is degenerate.
    """
    R = np.asarray(returns_window, dtype=float)
    m = np.asarray(market_window, dtype=float).reshape(-1)
    if R.ndim != 2 or m.shape[0] != R.shape[0]:
        raise ValueError("returns_window must be (T, N) with market_window of length T")

    T, N = R.shape
    mkt_ok = np.isfinite(m)
    n_mkt = int(mkt_ok.sum())
    out = np.full(N, np.nan, dtype=float)
    if n_mkt < 2:
        return out
    min_obs = max(2, int(np.ceil(min_obs_frac * n_mkt)))

    for j in range(N):
        ok = mkt_ok & np.isfinite(R[:, j])
        n = int(ok.sum())
        if n < min_obs:
            continue
        mj = m[ok]
        rj = R[ok, j]
        var = float(np.var(mj, ddof=1))
        if not np.isfinite(var) or var <= 0.0:
            continue
        cov = float(np.cov(rj, mj, ddof=1)[0, 1])
        beta_hat = cov / var
        out[j] = shrink_w * beta_hat + (1.0 - shrink_w) * 1.0
    return out
