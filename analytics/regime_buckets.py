"""analytics/regime_buckets.py -- PRE-REGISTERED regime-bucket analyzer for the
2026-07 replication (ruling R4). Reads a walk-forward result's stitched daily OOS
series (stitched_dates + stitched_equity_net) and reports net-of-cost performance
in the R4 regime buckets:

  1. SPY TREND: above vs below its 200-day MA (point-in-time; via peadbt.regime).
     The all-weather gate for the PRIMARY window (R4-a): spy_below_200ma bucket
     net Sharpe >= 0.0.
  2. CALENDAR LEGS (R4-b): 2018-10-01..2018-12-24 and 2020-02-19..2020-03-23,
     both INCLUSIVE. The 2020 crash leg is LOW-N: reported, but never the sole
     basis for a conclusion.

Definitions are FIXED here BEFORE the replication runs (pre-registration). This
module is ADDITIVE analysis on harness OUTPUT: it changes no params, no
thresholds, no harness topology. It reuses peadbt.regime (bucket_report /
regime_report / spy_regime_labels) so the per-bucket metrics match the existing,
unit-tested §4/§6 machinery. Pure + network-free: the SPY as-of function is
injected; a date lacking enough SPY history gets an 'unknown' label and is
reported, never guessed. Native floats / JSON-safe.
"""

from __future__ import annotations

from typing import Callable, Optional

from analytics import metrics as M
from peadbt.regime import (
    SPY_LOOKBACK,
    bucket_report,
    regime_report,
    spy_regime_labels,
)

# -- pre-registered calendar legs (fixed before any replication run) -----------
LEG_2018Q4 = ("2018-10-01", "2018-12-24")
LEG_2020CRASH = ("2020-02-19", "2020-03-23")
DEFAULT_LEGS: dict[str, tuple[str, str]] = {
    "leg_2018q4": LEG_2018Q4,
    "leg_2020crash": LEG_2020CRASH,
}
# R4-b: the 2020 crash leg is low-n -- reported, never the SOLE basis.
LOW_N_LEGS = ("leg_2020crash",)
# R4-a all-weather gate: spy_below_200ma net Sharpe >= this.
ALL_WEATHER_GATE = 0.0


def stitched_to_returns(dates: list[str], equity: list[float]) -> tuple[list[float], list[str]]:
    """Daily net returns from a stitched equity curve. Return dates are dates[1:]
    (each return is realized on its END date), matching peadbt.regime usage."""
    if len(dates) != len(equity) or len(equity) < 2:
        return [], []
    rets = [float(x) for x in M.daily_return(equity)]
    return rets, list(dates[1:])


def calendar_leg_labels(
    dates: list[str], legs: dict[str, tuple[str, str]] = DEFAULT_LEGS
) -> dict[str, str]:
    """Label each date with the first calendar leg it falls in (INCLUSIVE), else
    'other'. ISO date strings sort as dates."""
    out: dict[str, str] = {}
    for d in dates:
        s = str(d)
        lab = "other"
        for name, (a, b) in legs.items():
            if a <= s <= b:
                lab = name
                break
        out[d] = lab
    return out


def _gate_label(below_sharpe: Optional[float]) -> str:
    if below_sharpe is None:
        return "not-evaluable (no spy_below_200ma days / net Sharpe undefined)"
    if below_sharpe >= ALL_WEATHER_GATE:
        return "all-weather (spy_below_200ma net Sharpe >= 0)"
    return "NOT all-weather (spy_below_200ma net Sharpe < 0)"


def analyze(
    dates: list[str],
    equity: list[float],
    spy_asof_fn: Callable[[str, int], list],
    *,
    legs: dict[str, tuple[str, str]] = DEFAULT_LEGS,
    max_dd: float = 0.25,
    spy_lookback: int = SPY_LOOKBACK,
) -> dict:
    """Compute the R4 regime buckets from a stitched OOS series. `spy_asof_fn(d, n)`
    returns trailing SPY closes (<= d), point-in-time. `max_dd` is only used for the
    per-bucket SANITY verdict (small samples -- do not over-read)."""
    returns, rdates = stitched_to_returns(dates, equity)
    if not returns:
        return {"n_return_days": 0, "error": "empty or misaligned stitched series"}

    overall = bucket_report(returns, rdates, max_dd)
    spy = spy_regime_labels(rdates, spy_asof_fn, lookback=spy_lookback)
    trend = regime_report(returns, rdates, spy["trend"], max_dd)
    legmap = calendar_leg_labels(rdates, legs)
    legrep = regime_report(returns, rdates, legmap, max_dd)

    below = trend.get("spy_below_200ma", {}) or {}
    below_sharpe = below.get("net_sharpe")
    return {
        "n_return_days": len(returns),
        "date_span": [rdates[0], rdates[-1]],
        "overall": overall,
        "spy_trend_buckets": trend,
        "calendar_legs": legrep,
        "all_weather_gate": {
            "definition": "R4-a: spy_below_200ma net Sharpe >= 0.0",
            "spy_below_200ma_net_sharpe": below_sharpe,
            "spy_below_200ma_n_days": below.get("n_days"),
            "label": _gate_label(below_sharpe),
        },
        "low_n_legs": list(LOW_N_LEGS),
        "spy_vol_median": spy.get("vol_median"),
    }
