"""test_regime_buckets.py -- OFFLINE tests for the PRE-REGISTERED R4 regime-bucket
analyzer (analytics/regime_buckets.py) and the spinoff classifier
(scripts/enumerate_eodhd_spinoffs.py). Network-free: synthetic stitched series and a
synthetic point-in-time SPY as-of function.

Covers:
  (a) stitched_to_returns -- recovers daily returns aligned to dates[1:]; misaligned
      or too-short input -> ([], []).
  (b) calendar_leg_labels -- inclusive boundaries for the 2018Q4 and 2020-crash legs.
  (c) analyze -- a rising->falling SPY path routes late days into spy_below_200ma; the
      all-weather gate label tracks that bucket's net-Sharpe sign (R4-a).
  (d) classify_split -- ratio bands (forward / reverse / spinoff_like / other).
"""

from __future__ import annotations

import importlib.util
import os
from contextlib import contextmanager
from datetime import date, timedelta

from analytics.regime_buckets import (
    ALL_WEATHER_GATE,
    analyze,
    calendar_leg_labels,
    stitched_to_returns,
)


def _mkdates(n: int, start: date = date(2019, 1, 1)) -> list[str]:
    out: list[str] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _equity_from_returns(rets: list[float]) -> list[float]:
    eq = [1.0]
    for r in rets:
        eq.append(eq[-1] * (1.0 + r))
    return eq


@contextmanager
def _min_obs(n: int):
    """Temporarily relax ANALYTICS_MIN_OBS (default 20) so tiny synthetic buckets
    yield a defined Sharpe. metrics reads the env at call time (documented hook)."""
    prev = os.environ.get("ANALYTICS_MIN_OBS")
    os.environ["ANALYTICS_MIN_OBS"] = str(n)
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("ANALYTICS_MIN_OBS", None)
        else:
            os.environ["ANALYTICS_MIN_OBS"] = prev


# -- (a) stitched_to_returns ---------------------------------------------------


def test_stitched_to_returns_basic():
    dates = ["2019-01-02", "2019-01-03", "2019-01-04"]
    equity = [1.0, 1.1, 1.21]
    rets, rdates = stitched_to_returns(dates, equity)
    assert rdates == ["2019-01-03", "2019-01-04"]
    assert len(rets) == 2
    assert abs(rets[0] - 0.1) < 1e-9 and abs(rets[1] - 0.1) < 1e-9


def test_stitched_to_returns_bad_input():
    assert stitched_to_returns(["a", "b"], [1.0]) == ([], [])  # length mismatch
    assert stitched_to_returns(["a"], [1.0]) == ([], [])  # too short


# -- (b) calendar_leg_labels ---------------------------------------------------


def test_calendar_leg_labels_inclusive_boundaries():
    labs = calendar_leg_labels(
        [
            "2018-09-30",
            "2018-10-01",
            "2018-12-24",
            "2018-12-25",
            "2020-02-19",
            "2020-03-23",
            "2020-03-24",
            "2019-06-01",
        ]
    )
    assert labs["2018-09-30"] == "other"
    assert labs["2018-10-01"] == "leg_2018q4"
    assert labs["2018-12-24"] == "leg_2018q4"
    assert labs["2018-12-25"] == "other"
    assert labs["2020-02-19"] == "leg_2020crash"
    assert labs["2020-03-23"] == "leg_2020crash"
    assert labs["2020-03-24"] == "other"
    assert labs["2019-06-01"] == "other"


# -- (c) analyze ---------------------------------------------------------------


def test_analyze_gate_tracks_below_200ma_bucket():
    n = 12
    dates = _mkdates(n)
    # Returns on dates[1:]; late (below-200ma) days are all positive -> gate all-weather.
    rets = [0.001, -0.002, 0.003, -0.001, 0.002, 0.011, 0.009, 0.012, 0.008, 0.010, 0.009]
    equity = _equity_from_returns(rets)

    above = [100.0 + i * 0.1 for i in range(260)]  # last > 200-mean -> above
    below = [100.0 + i * 0.1 for i in range(200)] + [
        120.0 - j * 1.0 for j in range(60)
    ]  # ends far below its 200-mean -> below
    cut = dates[n // 2]

    def spy_asof(d, k):
        return below if d >= cut else above

    with _min_obs(1):
        res = analyze(dates, equity, spy_asof, max_dd=0.25)
    assert res["n_return_days"] == n - 1
    trend = res["spy_trend_buckets"]
    assert "spy_below_200ma" in trend and "spy_above_200ma" in trend
    gate = res["all_weather_gate"]
    s = gate["spy_below_200ma_net_sharpe"]
    assert s is not None and s > 0.0
    assert s >= ALL_WEATHER_GATE
    assert gate["label"].startswith("all-weather")
    assert res["low_n_legs"] == ["leg_2020crash"]


def test_analyze_empty_series():
    res = analyze(["a"], [1.0], lambda d, k: [])
    assert res["n_return_days"] == 0


# -- (d) classify_split (loaded from the script by path) -----------------------


def _load_classify_split():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scripts",
        "enumerate_eodhd_spinoffs.py",
    )
    spec = importlib.util.spec_from_file_location("enumerate_eodhd_spinoffs", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.classify_split


def test_classify_split_bands():
    cs = _load_classify_split()
    assert cs(2.0) == "forward_split"
    assert cs(3.0) == "forward_split"
    assert cs(0.2) == "reverse_split"
    assert cs(0.5) == "reverse_split"  # boundary <= 0.5
    assert cs(0.8865) == "spinoff_like"  # DHR->Veralto-style
    assert cs(0.75) == "spinoff_like"
    assert cs(1.0) == "other"
    assert cs(1.5) == "other"
