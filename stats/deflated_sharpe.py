"""stats/deflated_sharpe.py -- Deflated Sharpe Ratio (DSR) and its building blocks
(Probabilistic Sharpe Ratio + expected maximum Sharpe under multiple testing), per
Bailey & Lopez de Prado, "The Deflated Sharpe Ratio: Correcting for Selection Bias,
Backtest Overfitting and Non-Normality" (2014).

PURE functions with known-answer tests. The program-level anti-p-hacking rule
(results/test_ledger.json) requires every future verdict to report DSR against the
ledger's trial count, and a GO to clear DSR >= DSR_GO_THRESHOLD.

Sharpe INPUTS ARE PER-OBSERVATION (non-annualized). De-annualize before calling:
    sr_per_obs = sr_annual / sqrt(periods_per_year).
"""

from __future__ import annotations

import math

from scipy.stats import norm

# Euler-Mascheroni constant (used in the expected-maximum-Sharpe approximation).
EULER_GAMMA = 0.5772156649015329

# A GO additionally requires DSR >= this (program rule; see results/test_ledger.json).
DSR_GO_THRESHOLD = 0.95


def probabilistic_sharpe_ratio(
    sr: float, sr_benchmark: float, n_obs: int, skew: float, kurtosis: float
) -> float:
    """PSR: probability the true Sharpe exceeds `sr_benchmark`, given the estimate `sr`
    over `n_obs` observations with the given `skew` and `kurtosis` (NON-excess; normal=3).
    All Sharpe values PER-OBSERVATION. Returns a probability in (0, 1).

    PSR = Phi( (sr - sr_benchmark) * sqrt(n_obs - 1)
               / sqrt(1 - skew*sr + ((kurtosis - 1)/4) * sr^2) )
    """
    if n_obs < 2:
        raise ValueError("n_obs must be >= 2")
    var = 1.0 - skew * sr + ((kurtosis - 1.0) / 4.0) * sr * sr
    if var <= 0.0:
        raise ValueError("non-positive PSR variance term (check skew/kurtosis/sr)")
    z = (sr - sr_benchmark) * math.sqrt(n_obs - 1) / math.sqrt(var)
    return float(norm.cdf(z))


def expected_max_sharpe(sharpe_std: float, n_trials: int) -> float:
    """Expected MAXIMUM of `n_trials` independent Sharpe estimates whose cross-trial
    standard deviation is `sharpe_std` (the deflation benchmark SR0). PER-OBSERVATION.

    SR0 = sharpe_std * [ (1 - gamma) * Phi^-1(1 - 1/N) + gamma * Phi^-1(1 - 1/(N*e)) ]

    n_trials == 1 -> 0.0 (no selection, nothing to deflate). sharpe_std is the dispersion
    of the trial Sharpe ratios; when unknown, a conservative estimate is supplied by the
    caller (documented at the call site), never fabricated here.
    """
    if n_trials < 1:
        raise ValueError("n_trials must be >= 1")
    if n_trials == 1:
        return 0.0
    if sharpe_std < 0.0:
        raise ValueError("sharpe_std must be >= 0")
    e = math.e
    term = (1.0 - EULER_GAMMA) * norm.ppf(1.0 - 1.0 / n_trials) + EULER_GAMMA * norm.ppf(
        1.0 - 1.0 / (n_trials * e)
    )
    return float(sharpe_std * term)


def deflated_sharpe_ratio(
    sr: float,
    n_obs: int,
    skew: float,
    kurtosis: float,
    n_trials: int,
    sharpe_std: float,
) -> float:
    """DSR: PSR benchmarked against the expected maximum Sharpe of `n_trials` trials.
    Probability in (0, 1) that the selected strategy's true Sharpe is positive AFTER
    correcting for selection bias, sample length and non-normality. All Sharpe values
    PER-OBSERVATION. A GO requires DSR >= DSR_GO_THRESHOLD.
    """
    sr0 = expected_max_sharpe(sharpe_std, n_trials)
    return probabilistic_sharpe_ratio(sr, sr0, n_obs, skew, kurtosis)
