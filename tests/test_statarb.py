"""
test_statarb.py — OFFLINE statistical-arbitrage (PCA residual reversal) tests,
network-free with a SYNTHETIC injected panel (no MarketDataService, no Polygon).

The panel is built as (known common factor + independent mean-reverting OU
residual per stock), so the factor model should isolate the factor and the
s-score should trade the residual reversion. Covers:
  (a) NO LOOK-AHEAD — factors/s-scores/positions at date D are unchanged when
      future rows are appended (decisions use only <= D data);
  (b) on the designed reversion panel the book is GROSS-positive and costs make
      NET < gross;
  (c) the book is dollar-neutral each day within tolerance (and gross-capped);
  (d) a ticker with insufficient history is EXCLUDED that day, not fabricated;
  (e) headline metrics are wired through analytics/, not reimplemented.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta

import numpy as np

from analytics import metrics as M
from backtest.costs import CostModel
from config.settings import Settings
from statarb.data_panel import Panel
from statarb.engine import StatArbBacktester

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── synthetic panel: common factor + independent OU residuals ─────────────────


def _bdays(start: date, n: int) -> list[date]:
    out: list[date] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _ou_arrays(seed: int = 0, T: int = 380, N: int = 15, phi: float = 0.85):
    """Return (prices, returns) for T days × N stocks: r = beta·factor + residual,
    where the residual price is an independent OU (AR(1), phi) process per stock —
    idiosyncratic and mean-reverting, so PCA extracts the factor and the s-score
    trades the residual. Deterministic given `seed`."""
    rng = np.random.default_rng(seed)
    f = rng.normal(0.0, 0.025, T)  # common factor return (dominates variance)
    betas = np.linspace(0.9, 1.1, N)
    u = np.zeros((T, N))  # residual "price" (OU)
    for t in range(1, T):
        u[t] = phi * u[t - 1] + rng.normal(0.0, 0.02, N)
    e = np.zeros((T, N))
    e[1:] = u[1:] - u[:-1]  # residual returns
    r = betas[None, :] * f[:, None] + e
    r[0] = 0.0
    prices = 100.0 * np.cumprod(1.0 + r, axis=0)
    returns = np.full((T, N), np.nan)
    returns[1:] = prices[1:] / prices[:-1] - 1.0
    return prices, returns


def _panel(prices: np.ndarray, returns: np.ndarray) -> Panel:
    T, N = prices.shape
    return Panel(
        dates=_bdays(date(2022, 1, 3), T),
        tickers=[f"T{j}" for j in range(N)],
        prices=prices,
        returns=returns,
        dropped=[],
    )


def _settings() -> Settings:
    s = Settings()
    s.statarb_lookback_days = 60
    s.statarb_n_factors = 1
    s.statarb_s_open = 1.0
    s.statarb_s_close = 0.3
    s.statarb_gross_leverage = 1.0
    s.statarb_initial_capital = 100000.0
    s.backtest_slippage_bps = 5.0
    return s


def _engine(panel: Panel, settings: Settings) -> StatArbBacktester:
    return StatArbBacktester(
        panel=panel,
        settings=settings,
        cost_model=CostModel(0.0, 0.0, settings.backtest_slippage_bps, 0.0),
        market_data=None,
    )


# ── (a) NO LOOK-AHEAD ─────────────────────────────────────────────────────────


def test_no_lookahead_signals_and_positions():
    s = _settings()
    prices, returns = _ou_arrays(seed=0, T=380)
    # P1 = first 320 rows; P2 = the full 380 rows. P1's rows are byte-identical to
    # P2's first 320 (same array), so any leak from future rows would show up.
    T1 = 320
    p1 = _panel(prices[:T1].copy(), returns[:T1].copy())
    p2 = _panel(prices.copy(), returns.copy())
    start = p1.dates[s.statarb_lookback_days]

    r1 = _engine(p1, s).run(start)
    r2 = _engine(p2, s).run(start)

    rec1 = {d["date"]: d for d in r1.daily}
    rec2 = {d["date"]: d for d in r2.daily}
    common = sorted(set(rec1) & set(rec2))
    ok = len(common) >= 2

    def _same_scores(a, b):
        if set(a) != set(b):
            return False
        for k in a:
            va, vb = a[k], b[k]
            if (va is None) != (vb is None):
                return False
            if va is not None and abs(va - vb) > 1e-12:
                return False
        return True

    if ok:
        for d in common:
            same_s = _same_scores(rec1[d]["sscores"], rec2[d]["sscores"])
            same_w = rec1[d]["weights"].keys() == rec2[d]["weights"].keys() and all(
                abs(rec1[d]["weights"][k] - rec2[d]["weights"][k]) < 1e-12
                for k in rec1[d]["weights"]
            )
            if not (same_s and same_w):
                ok = False
                break
    # Direct point-in-time check: the as-of signal at a fixed row is identical.
    t = 200
    direct = _same_scores(_engine(p1, s)._sscores_asof(t), _engine(p2, s)._sscores_asof(t))
    check(
        "no_lookahead_signals_and_positions",
        ok and direct,
        f"common_dates={len(common)} direct_asof_match={direct}",
    )


# ── (b) gross-positive edge; costs make net < gross ───────────────────────────


def test_gross_positive_net_below_gross():
    s = _settings()
    prices, returns = _ou_arrays(seed=0, T=320)
    panel = _panel(prices, returns)
    res = _engine(panel, s).run(panel.dates[s.statarb_lookback_days])
    sm = res.summary
    g = sm["gross"]["total_return"]
    n = sm["total_return"]
    ok = (
        g is not None
        and n is not None
        and g > 0.0  # captures the designed reversion
        and n < g  # costs erode it
        and sm["total_costs"] > 0.0
        and sm["n_round_trips"] > 0
    )
    check(
        "gross_positive_net_below_gross",
        ok,
        f"gross={g:.3f} net={n:.3f} costs={sm['total_costs']:.1f} trips={sm['n_round_trips']}",
    )


# ── (c) dollar-neutral each day, within a gross cap ───────────────────────────


def test_dollar_neutral_within_gross_cap():
    s = _settings()
    prices, returns = _ou_arrays(seed=0, T=320)
    panel = _panel(prices, returns)
    res = _engine(panel, s).run(panel.dates[s.statarb_lookback_days])

    max_net = 0.0
    max_gross_err = 0.0
    n_active = 0
    for d in res.daily:
        w = d["weights"]
        if not w:
            continue
        n_active += 1
        max_net = max(max_net, abs(sum(w.values())))
        max_gross_err = max(
            max_gross_err, abs(sum(abs(v) for v in w.values()) - s.statarb_gross_leverage)
        )
    ok = n_active > 0 and max_net < 1e-9 and max_gross_err < 1e-9
    check(
        "dollar_neutral_within_gross_cap",
        ok,
        f"active_days={n_active} max|sum w|={max_net:.2e} max_gross_err={max_gross_err:.2e}",
    )


# ── (d) insufficient history → excluded that day, not fabricated ──────────────


def test_insufficient_history_excluded():
    s = _settings()
    prices, returns = _ou_arrays(seed=0, T=320)
    # Make T0 a "late IPO": no data (NaN) for the first 100 rows.
    cut = 100
    prices[:cut, 0] = np.nan
    returns[:cut, 0] = np.nan
    panel = _panel(prices, returns)
    bt = _engine(panel, s)

    # Early rebalance (t=60): window [1..60] sits inside the NaN region → excluded.
    early = bt._sscores_asof(60)
    # Later rebalance (t=200): window [141..200] is fully after the gap → included.
    late = bt._sscores_asof(200)

    ok = (
        "T0" not in early  # excluded while history is insufficient (not fabricated)
        and "T1" in early  # a full-history peer is still considered
        and "T0" in late  # re-included once it has a full window
        and "T1" in late
    )
    check(
        "insufficient_history_excluded",
        ok,
        f"T0_early={'T0' in early} T0_late={'T0' in late}",
    )


# ── (e) metrics wired through analytics/, not reimplemented ────────────────────


def test_metrics_wired_through_analytics():
    s = _settings()
    prices, returns = _ou_arrays(seed=0, T=320)
    panel = _panel(prices, returns)
    res = _engine(panel, s).run(panel.dates[s.statarb_lookback_days])
    sm = res.summary
    eq_net, eq_gross = res.equity_net, res.equity_gross
    ret_net = M.daily_return(eq_net)

    wired = (
        sm["total_return"] == M.total_return(eq_net)
        and sm["sharpe"] == M.sharpe(ret_net)
        and sm["sortino"] == M.sortino(ret_net)
        and sm["max_drawdown"] == M.max_drawdown(eq_net)
        and sm["win_rate"] == M.win_rate(res.round_trips)
        and sm["profit_factor"] == M.profit_factor(res.round_trips)
        and sm["gross"]["total_return"] == M.total_return(eq_gross)
    )
    check("metrics_wired_through_analytics", wired, f"sharpe={sm['sharpe']}")


if __name__ == "__main__":
    test_no_lookahead_signals_and_positions()
    test_gross_positive_net_below_gross()
    test_dollar_neutral_within_gross_cap()
    test_insufficient_history_excluded()
    test_metrics_wired_through_analytics()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} statarb checks passed")
    sys.exit(0 if passed == len(results) else 1)
