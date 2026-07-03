"""test_lowvol.py -- OFFLINE tests for the C1 / H1b low-volatility book. Network-free:
synthetic Panel + fake PIT membership. Covers the realized-vol signal, dollar-neutral / beta
-scaled construction (long low-vol / short high-vol), the engine rebalance + PIT gate +
no-look-ahead, and the pre-registered verdict.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from lowvol.engine import LowVolBacktester
from lowvol.portfolio import target_weights
from lowvol.signal import realized_vol_scores
from lowvol.walkforward import beta_sign_constant, evaluate_verdict, worst_calendar_month
from statarb.data_panel import Panel, build_panel


def _panel(returns_by_ticker: dict, n: int) -> Panel:
    """Build a Panel from per-ticker daily-return lists (length n; row 0 return = NaN)."""
    tickers = list(returns_by_ticker)
    dates = [date(2020, 1, 1) + timedelta(days=i) for i in range(n)]
    prices = np.full((n, len(tickers)), np.nan)
    returns = np.full((n, len(tickers)), np.nan)
    for j, tk in enumerate(tickers):
        r = returns_by_ticker[tk]
        px = [100.0]
        for i in range(1, n):
            px.append(px[-1] * (1.0 + r[i]))
        prices[:, j] = px
        returns[1:, j] = np.array(px[1:]) / np.array(px[:-1]) - 1.0
    return Panel(dates=dates, tickers=tickers, prices=prices, returns=returns, dropped=[])


# -- signal --------------------------------------------------------------------


def test_realized_vol_scores_orders_and_excludes():
    rng = np.random.default_rng(0)
    T = 80
    low = rng.normal(0, 0.001, T)
    high = rng.normal(0, 0.05, T)
    R = np.column_stack([low, high])
    vols = realized_vol_scores(R)
    assert vols[0] < vols[1]  # low-vol column ranks below high-vol
    # insufficient obs -> NaN
    sparse = np.full((T, 1), np.nan)
    sparse[:3, 0] = 0.01
    assert np.isnan(realized_vol_scores(sparse)[0])


# -- portfolio -----------------------------------------------------------------


def test_target_weights_longs_low_vol_dollar_neutral():
    # one sector, 6 names, vol ascending A<B<...<F
    vols = {c: v for c, v in zip("ABCDEF", [0.1, 0.2, 0.3, 0.4, 0.5, 0.6])}
    sectors = {c: "TECH" for c in "ABCDEF"}
    w = target_weights(
        vols, sectors, n_buckets=2, gross_target=2.0, per_name_cap=1.0, min_sector_names=2
    )
    longs = {k for k, v in w.items() if v > 0}
    shorts = {k for k, v in w.items() if v < 0}
    assert longs == {"A", "B", "C"}  # lowest vol -> long
    assert shorts == {"D", "E", "F"}  # highest vol -> short
    assert abs(sum(v for v in w.values() if v > 0) - 1.0) < 1e-9  # long leg = gross/2
    assert abs(sum(v for v in w.values() if v < 0) + 1.0) < 1e-9  # short leg = -gross/2


def test_target_weights_beta_scaled_not_dollar_neutral():
    vols = {c: v for c, v in zip("ABCDEF", [0.1, 0.2, 0.3, 0.4, 0.5, 0.6])}
    sectors = {c: "TECH" for c in "ABCDEF"}
    betas = {"A": 0.5, "B": 0.6, "C": 0.7, "D": 1.3, "E": 1.4, "F": 1.5}  # low-vol = low-beta
    w = target_weights(
        vols,
        sectors,
        2,
        gross_target=2.0,
        per_name_cap=1.0,
        min_sector_names=2,
        beta_scaled=True,
        betas=betas,
    )
    long_leg = sum(v for v in w.values() if v > 0)
    short_leg = -sum(v for v in w.values() if v < 0)
    assert abs((long_leg + short_leg) - 2.0) < 1e-9  # total gross preserved
    assert long_leg > short_leg  # long low-beta leg is scaled UP (ex-ante beta neutral)


# -- engine: PIT gate + no-look-ahead ------------------------------------------


def _six_sector_panel(n=80):
    rng = np.random.default_rng(1)
    vols = {"A": 0.005, "B": 0.008, "C": 0.011, "D": 0.03, "E": 0.04, "F": 0.05}
    rbt = {"SPY": rng.normal(0.0003, 0.01, n)}
    for tk, s in vols.items():
        rbt[tk] = rng.normal(0.0, s, n)
    for tk in rbt:
        rbt[tk][0] = np.nan
    return _panel(rbt, n), {tk: "TECH" for tk in vols}


def test_engine_pit_gate_excludes_nonmembers():
    panel, sectors = _six_sector_panel()

    class Gate:  # only A..E are members; F is gated out on every date
        def is_member(self, name, d):
            return name in {"A", "B", "C", "D", "E"}

    bt = LowVolBacktester(panel, sectors, vol_window=20, n_buckets=2, membership=Gate())
    vols = bt._vols_at(40)
    assert "F" not in vols and "A" in vols  # PIT gate removed F


def test_engine_runs_and_no_lookahead():
    panel, sectors = _six_sector_panel(n=80)
    bt = LowVolBacktester(panel, sectors, vol_window=20, n_buckets=2)
    res = bt.run_rows(21, 79)
    assert len(res.equity_net) == 79 - 21 + 1
    # no look-ahead: scores at t are identical whether or not later rows exist
    w40_full = bt._weights_at(40)
    trunc = Panel(
        dates=panel.dates[:41],
        tickers=panel.tickers,
        prices=panel.prices[:41],
        returns=panel.returns[:41],
        dropped=[],
    )
    bt2 = LowVolBacktester(trunc, sectors, vol_window=20, n_buckets=2)
    assert bt._weights_at(40) == bt2._weights_at(40) == w40_full


# -- verdict + helpers ---------------------------------------------------------


def test_evaluate_verdict_pass_and_fail():
    good = {
        "net_sharpe": 0.5,
        "profit_factor": 1.1,
        "pct_positive_windows": 70.0,
        "max_drawdown": 0.10,
        "aligned_beta": 0.05,
    }
    assert evaluate_verdict(good)["go"] is True
    bad = {**good, "net_sharpe": 0.1}  # below 0.3
    assert evaluate_verdict(bad)["go"] is False
    assert evaluate_verdict({**good, "aligned_beta": None})["go"] is False  # None fails
    assert len(evaluate_verdict(good)["checks"]) == 5  # no momentum tripwire


def test_build_panel_nonpositive_price_is_nan():
    # a total-return adjusted_close underflowing to 0 must become NaN, not a +inf return
    class FakeMD:
        def get_closes_asof(self, tk, end, n):
            # AAA: an exact-zero underflow; CCC: a near-zero underflow off its ~200 median (KBL-like)
            return {
                "AAA": [10.0, 0.0, 12.0, 13.0, 14.0, 15.0],
                "BBB": [5.0] * 6,
                "CCC": [200.0, 0.001, 210.0, 205.0, 215.0, 208.0],
            }[tk]

    p = build_panel(
        FakeMD(), ["AAA", "BBB", "CCC"], "2020-01-06", "2020-01-10", lookback_days=1, buffer_days=0
    )
    ja, jc = p.tickers.index("AAA"), p.tickers.index("CCC")
    assert np.isnan(p.prices[:, ja]).any()  # exact-zero underflow -> NaN
    assert np.isnan(p.prices[1, jc])  # 0.001 (<1% of ~208 median) -> NaN
    assert not np.isinf(p.returns).any()  # no +inf / absurd returns anywhere


def test_helpers():
    assert abs(worst_calendar_month(["2020-01-01", "2020-02-01"], [0.01, -0.05]) - (-0.05)) < 1e-9
    assert beta_sign_constant([-0.2, -0.3, -0.1]) is True
    assert beta_sign_constant([-0.2, 0.3]) is False
