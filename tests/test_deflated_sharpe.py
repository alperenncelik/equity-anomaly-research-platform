"""test_deflated_sharpe.py -- known-answer tests for the Deflated Sharpe Ratio and its
building blocks (Bailey & Lopez de Prado 2014). Reference values recomputed independently
via scipy.stats.norm.
"""

from __future__ import annotations

import math

from scipy.stats import norm

from stats.deflated_sharpe import (
    EULER_GAMMA,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    probabilistic_sharpe_ratio,
)


def test_psr_at_benchmark_is_half():
    # sr == benchmark -> z = 0 -> Phi(0) = 0.5
    assert abs(probabilistic_sharpe_ratio(0.2, 0.2, 50, 0.0, 3.0) - 0.5) < 1e-12


def test_psr_gaussian_known_answer():
    # sr=0.1, benchmark=0, n=101, normal -> z = 0.1*10/sqrt(1.005)
    got = probabilistic_sharpe_ratio(0.1, 0.0, 101, 0.0, 3.0)
    z = 0.1 * math.sqrt(100) / math.sqrt(1.005)
    assert abs(got - float(norm.cdf(z))) < 1e-12
    assert abs(got - 0.8407413278013518) < 1e-12


def test_psr_rejects_bad_inputs():
    for bad in (
        lambda: probabilistic_sharpe_ratio(0.1, 0.0, 1, 0.0, 3.0),  # n_obs < 2
        lambda: probabilistic_sharpe_ratio(0.5, 0.0, 100, 5.0, 3.0),  # var term < 0 (high skew)
    ):
        try:
            bad()
            raise AssertionError("expected ValueError")
        except ValueError:
            pass


def test_expected_max_sharpe_edges():
    assert expected_max_sharpe(5.0, 1) == 0.0  # no selection
    assert expected_max_sharpe(0.0, 10) == 0.0  # zero dispersion
    # known answer, recomputed independently
    ref = (1 - EULER_GAMMA) * norm.ppf(0.9) + EULER_GAMMA * norm.ppf(1 - 1 / (10 * math.e))
    assert abs(expected_max_sharpe(1.0, 10) - float(ref)) < 1e-12
    assert abs(expected_max_sharpe(1.0, 10) - 1.57459830134575) < 1e-9


def test_expected_max_sharpe_monotone_in_trials():
    vals = [expected_max_sharpe(1.0, n) for n in (2, 5, 10, 100, 1000)]
    assert all(b > a for a, b in zip(vals, vals[1:]))  # more trials -> higher benchmark


def test_dsr_reduces_to_psr_when_one_trial():
    got = deflated_sharpe_ratio(0.2, 200, 0.0, 3.0, 1, 0.5)
    assert abs(got - probabilistic_sharpe_ratio(0.2, 0.0, 200, 0.0, 3.0)) < 1e-12


def test_dsr_deflates_with_more_trials():
    d1 = deflated_sharpe_ratio(0.2, 200, 0.0, 3.0, 1, 0.5)
    d2 = deflated_sharpe_ratio(0.2, 200, 0.0, 3.0, 2, 0.5)
    d20 = deflated_sharpe_ratio(0.2, 200, 0.0, 3.0, 20, 0.5)
    assert d1 > d2 > d20
    assert 0.0 <= d20 <= d2 <= d1 <= 1.0
    assert abs(d1 - 0.9973933515052851) < 1e-12
