"""surprise/robustness.py -- PURE daily-row sub-period partition (same cuts as OP/investment).

Partitions an event-driven book's DAILY return series by calendar date into sub-period A
(date <= 2020-12-31), B (>= 2021-01-01), and the 2022 bear (subset of B), and recomputes net
Sharpe, aligned |beta| (same daily rows vs SPY), max drawdown, net return and daily obs per
partition. Reuses analytics.metrics + cashprof.engine._aligned_beta. No IO, no network.
"""

from __future__ import annotations

from analytics import metrics as M
from cashprof.engine import _aligned_beta, _compound, _f

A_MAX = "2020-12-31"
B_MIN = "2021-01-01"
Y2022 = ("2022-01-01", "2022-12-31")


def _equity(returns: list) -> list:
    eq = [1.0]
    for r in returns:
        eq.append(eq[-1] * (1.0 + r) if r == r else eq[-1])  # NaN -> carry
    return eq


def _block(dates: list, net: list, mkt: list, lo: str, hi: str) -> dict:
    idx = [i for i, d in enumerate(dates) if lo <= str(d)[:10] <= hi]
    n = [net[i] for i in idx]
    m = [mkt[i] for i in idx]
    beta = _aligned_beta(n, m)
    return {
        "net_sharpe": M.sharpe(n),
        "aligned_beta": beta,
        "aligned_abs_beta": abs(beta) if beta is not None else None,
        "max_drawdown": M.max_drawdown(_equity(n)),
        "net_return": _compound(n),
        "n_days": len(n),
    }


def partition_daily(dates: list, net_returns: list, market_returns: list) -> dict:
    """A / B / 2022 / full sub-period blocks from the daily net + market return rows."""
    return {
        "sub_period_A": _block(dates, net_returns, market_returns, "0000-00-00", A_MAX),
        "sub_period_B": _block(dates, net_returns, market_returns, B_MIN, "9999-99-99"),
        "regime_2022": _block(dates, net_returns, market_returns, Y2022[0], Y2022[1]),
        "full_sample": {
            "net_sharpe": M.sharpe(net_returns),
            "aligned_abs_beta": (
                abs(_aligned_beta(net_returns, market_returns))
                if _aligned_beta(net_returns, market_returns) is not None
                else None
            ),
            "max_drawdown": M.max_drawdown(_equity(net_returns)),
            "net_return": _compound(net_returns),
            "n_days": len(net_returns),
        },
    }


def daily_returns_and_market(res, market_data, benchmark: str = "SPY", price_lookback: int = 5):
    """From a PeadMcResult, the daily NET + GROSS returns and the aligned SPY daily returns on
    IDENTICAL rows (SPY close per the SAME business day the book is marked on -- never a
    positionally-zipped de-phased series). Returns (dates, net_ret, gross_ret, mkt_ret)."""
    dates = res.dates
    net_ret = [float(x) for x in M.daily_return([res.equity_net[0], *res.equity_net]).tolist()] if res.equity_net else []
    gross_ret = [float(x) for x in M.daily_return([res.equity_gross[0], *res.equity_gross]).tolist()] if res.equity_gross else []
    spy_close = []
    for d in dates:
        closes = market_data.get_closes_asof(benchmark, d, price_lookback)
        spy_close.append(float(closes[-1]) if closes else float("nan"))
    mkt_ret = [float("nan")]
    for i in range(1, len(spy_close)):
        a, b = spy_close[i - 1], spy_close[i]
        mkt_ret.append(b / a - 1.0 if a == a and b == b and a > 0.0 else float("nan"))
    # align lengths (daily_return of [e0,*eq] has len == len(eq))
    m = min(len(dates), len(net_ret), len(gross_ret), len(mkt_ret))
    return dates[:m], net_ret[:m], gross_ret[:m], mkt_ret[:m]


def _corr(a: list, b: list) -> float | None:
    """Pearson on identical, overlapping, finite rows (a and b share the business-day axis)."""
    import numpy as np

    aa = np.asarray(a, dtype=float)
    bb = np.asarray(b, dtype=float)
    ok = np.isfinite(aa) & np.isfinite(bb)
    if int(ok.sum()) < 20:
        return None
    if float(np.std(aa[ok])) == 0.0 or float(np.std(bb[ok])) == 0.0:
        return None
    return _f(float(np.corrcoef(aa[ok], bb[ok])[0, 1]))
