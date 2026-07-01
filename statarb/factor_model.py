"""
statarb/factor_model.py — POINT-IN-TIME PCA factor model (Avellaneda-Lee style).

At a rebalance date D, given ONLY the trailing window of the cross-section of
returns (rows <= D, no look-ahead), we:
  (a) standardize each stock's returns over the window,
  (b) PCA via SVD of the standardized matrix → the top-K principal components are
      the factor return series (orthonormal, span = the AL "eigenportfolio"
      factor space),
  (c) regress each stock's RAW returns on those K factors (with an intercept) →
      the RESIDUAL return series is what the s-score trades.

No look-ahead: the window, the standardization stats, the factors and the betas
all come from data <= D only. Pure numpy (SVD) — no runtime deps, no sklearn.
Native float64 throughout.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class ResidualModel:
    residuals: np.ndarray  # (L × M) residual returns, columns aligned to the input
    k_factors: int  # number of PCA factors actually used
    explained_variance: float  # fraction of standardized variance in the K factors


def residualize(window_returns: np.ndarray, n_factors: int) -> ResidualModel:
    """PCA-residualize a clean (no-NaN) window of returns.

    Args:
        window_returns: (L × M) float array, L days × M stocks, finite (the caller
                        excludes any stock with a NaN or zero-variance in-window).
        n_factors:      max principal components to keep as risk factors; the used
                        count is clamped to min(n_factors, M-1, L-1, rank).

    Returns a ResidualModel whose residuals[:, j] is stock j's residual return
    series over the window (the mean-reverting process the s-score models).
    """
    R = np.asarray(window_returns, dtype=float)
    L, M = R.shape

    mu = R.mean(axis=0)
    sd = R.std(axis=0)
    sd_safe = np.where(sd > 0.0, sd, 1.0)  # a constant column contributes no factor
    Y = (R - mu) / sd_safe  # standardized (L × M)

    k = int(max(1, min(n_factors, M - 1, L - 1)))

    # SVD of the standardized cross-section; left singular vectors U are the
    # (orthonormal) principal-component time series — the factor returns.
    U, S, _Vt = np.linalg.svd(Y, full_matrices=False)
    F = U[:, :k]  # (L × k) orthonormal factor returns
    total_var = float(np.sum(S**2))
    explained = float(np.sum(S[:k] ** 2) / total_var) if total_var > 0 else 0.0

    # Regress RAW returns on [intercept, F] for every stock at once (least squares
    # with an explicit intercept → residuals are mean-zero and factor-orthogonal).
    X = np.column_stack([np.ones(L), F])  # (L × (k+1))
    coef, _res, _rank, _sv = np.linalg.lstsq(X, R, rcond=None)  # ((k+1) × M)
    residuals = R - X @ coef  # (L × M)

    return ResidualModel(residuals=residuals, k_factors=k, explained_variance=explained)
