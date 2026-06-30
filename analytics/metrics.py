"""
analytics/metrics.py — performance metrics. PURE functions, no IO.

Conventions (pinned)
--------------------
* Annualization: 252 trading days.
* Standard deviation: sample, ddof=1.
* Risk-free: ANALYTICS_RF_ANNUAL (default 0.0) → rf_daily = rf_annual / 252.
* Minimum sample: ANALYTICS_MIN_OBS (default 20) daily observations are required
  for the ratio/dispersion metrics (volatility, sharpe, sortino, calmar);
  below that they return None rather than a noisy value.
* Every metric returns a native Python float or None. NaN/inf collapse to None,
  and undefined cases (zero dispersion, no losses, short history) return None
  rather than 0 or inf — so results are always JSON/checkpoint safe.

Sortino convention: downside deviation = sqrt( mean( min(0, r - rf_daily)^2 ) )
with the denominator = N (ALL observations, not just the downside ones) and the
minimum acceptable return (MAR) = rf_daily.

Calmar convention: annualized_return / |max_drawdown|, where annualized_return =
(E_last/E_first)^(252/N) - 1 over whatever history is supplied (used even when
that is shorter than the conventional 36 months).
"""

from __future__ import annotations

import math
import os

import numpy as np

TRADING_DAYS = 252


# ── config / safety helpers ─────────────────────────────────────────────────────


def _default_rf_annual() -> float:
    raw = os.getenv("ANALYTICS_RF_ANNUAL")
    if raw is None or raw.strip() == "":
        return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _min_obs() -> int:
    raw = os.getenv("ANALYTICS_MIN_OBS")
    if raw is None or raw.strip() == "":
        return 20
    try:
        return int(float(raw))
    except ValueError:
        return 20


def _rf_daily(rf_annual: float | None) -> float:
    annual = _default_rf_annual() if rf_annual is None else rf_annual
    return annual / TRADING_DAYS


def _safe(x):
    """Native float, or None for None / non-finite (NaN, inf)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _arr(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


# ── return series ───────────────────────────────────────────────────────────────


def daily_return(equity_series) -> np.ndarray:
    """Simple daily returns r_t = E_t / E_{t-1} - 1. Empty array if < 2 points."""
    e = _arr(equity_series)
    if e.size < 2:
        return np.array([])
    prev = e[:-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = e[1:] / prev - 1.0
    return r


def total_return(equity_series):
    """E_last / E_first - 1."""
    e = _arr(equity_series)
    if e.size < 2 or e[0] == 0:
        return None
    return _safe(e[-1] / e[0] - 1.0)


# ── dispersion / ratio metrics (require min sample) ─────────────────────────────


def volatility(returns, periods: int = TRADING_DAYS):
    """Annualized volatility: std(r, ddof=1) * sqrt(252)."""
    r = _arr(returns)
    if r.size < _min_obs():
        return None
    return _safe(np.std(r, ddof=1) * math.sqrt(periods))


def sharpe(returns, rf_annual: float | None = None):
    """(mean(r) - rf_daily) / std(r, ddof=1) * sqrt(252)."""
    r = _arr(returns)
    if r.size < _min_obs():
        return None
    sd = float(np.std(r, ddof=1))
    if sd == 0:
        return None
    return _safe((float(np.mean(r)) - _rf_daily(rf_annual)) / sd * math.sqrt(TRADING_DAYS))


def sortino(returns, rf_annual: float | None = None):
    """(mean(r) - rf_daily) / downside_dev * sqrt(252); downside_dev uses N in
    the denominator and MAR = rf_daily (see module docstring)."""
    r = _arr(returns)
    if r.size < _min_obs():
        return None
    rf_d = _rf_daily(rf_annual)
    downside = np.minimum(0.0, r - rf_d)
    dd = math.sqrt(float(np.mean(downside**2)))
    if dd == 0:
        return None
    return _safe((float(np.mean(r)) - rf_d) / dd * math.sqrt(TRADING_DAYS))


def max_drawdown(equity_series):
    """Largest peak-to-trough decline; returned as a positive magnitude."""
    e = _arr(equity_series)
    if e.size < 2:
        return None
    run_max = np.maximum.accumulate(e)
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = e / run_max - 1.0
    if not np.all(np.isfinite(dd)):
        return None
    return _safe(abs(float(dd.min())))


def calmar(returns, equity_series, rf_annual: float | None = None):
    """annualized_return / |max_drawdown| over the supplied history."""
    r = _arr(returns)
    e = _arr(equity_series)
    if r.size < _min_obs():
        return None
    mdd = max_drawdown(e)
    if mdd is None or mdd == 0:
        return None
    tr = total_return(e)
    if tr is None:
        return None
    n = r.size
    ann = (1.0 + tr) ** (TRADING_DAYS / n) - 1.0
    return _safe(ann / abs(mdd))


# ── trade-based metrics (round-trips from the journal) ──────────────────────────


def win_rate(round_trips):
    """#winners / #closed round-trips. None if there are no closed trips."""
    closed = [t for t in (round_trips or []) if t.get("pnl") is not None]
    if not closed:
        return None
    winners = sum(1 for t in closed if t["pnl"] > 0)
    return _safe(winners / len(closed))


def profit_factor(round_trips):
    """sum(winning pnl) / |sum(losing pnl)|. None if there are no losses
    (undefined — deliberately not inf) or no closed trips."""
    pnls = [t["pnl"] for t in (round_trips or []) if t.get("pnl") is not None]
    if not pnls:
        return None
    wins = sum(p for p in pnls if p > 0)
    losses = sum(p for p in pnls if p < 0)
    if losses == 0:
        return None
    return _safe(wins / abs(losses))
