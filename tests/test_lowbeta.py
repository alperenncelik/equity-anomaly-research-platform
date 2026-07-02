"""tests/test_lowbeta.py — network-free tests for the lowbeta (BAB) package.

Covers, with known-answer synthetic data:
  * shrunk beta estimation (exact linear returns → exact shrunk beta);
  * target-weight construction (ex-ante beta neutrality of the legs, sector
    minimums, per-name cap truncation WITHOUT renormalization);
  * engine accounting (profitable alpha book, net <= gross under costs,
    borrow reduces net, no-look-ahead invariant);
  * pure verdict + regime-gate mapping against the pre-registered bars.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from backtest.costs import CostModel
from lowbeta.engine import LowBetaBacktester
from lowbeta.portfolio import target_weights
from lowbeta.signal import shrunk_betas
from lowbeta.walkforward import evaluate_verdict, regime_gate
from statarb.data_panel import Panel


# ── synthetic panel helpers ───────────────────────────────────────────────────


def _bdays(n: int, start: date = date(2024, 1, 1)) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _panel_from_returns(returns: np.ndarray, tickers: list[str], p0: float = 100.0) -> Panel:
    """Build a Panel whose row-0 return is NaN (matching build_panel)."""
    T, N = returns.shape
    prices = np.empty((T, N))
    prices[0, :] = p0
    for t in range(1, T):
        prices[t, :] = prices[t - 1, :] * (1.0 + returns[t, :])
    rets = np.full_like(prices, np.nan)
    rets[1:, :] = prices[1:, :] / prices[:-1, :] - 1.0
    return Panel(
        dates=_bdays(T), tickers=list(tickers), prices=prices, returns=rets, dropped=[]
    )


def _alpha_beta_panel(
    T: int = 320,
    n_low: int = 10,
    n_high: int = 10,
    alpha: float = 0.001,
    seed: int = 7,
) -> tuple[Panel, dict[str, str]]:
    """Universe of n_low beta-0.5 names with +alpha/day and n_high beta-1.5
    names with -alpha/day, plus SPY (zero-drift noise). One sector."""
    rng = np.random.default_rng(seed)
    mkt = rng.normal(0.0, 0.01, size=T)
    mkt[0] = 0.0
    cols = []
    names = []
    for i in range(n_low):
        cols.append(0.5 * mkt + alpha)
        names.append(f"LO{i}")
    for i in range(n_high):
        cols.append(1.5 * mkt - alpha)
        names.append(f"HI{i}")
    cols.append(mkt)
    names.append("SPY")
    R = np.column_stack(cols)
    R[0, :] = 0.0
    panel = _panel_from_returns(R, names)
    sectors = {tk: "Tech" for tk in names if tk != "SPY"}
    return panel, sectors


# ── signal ────────────────────────────────────────────────────────────────────


def test_shrunk_beta_exact_on_linear_returns():
    rng = np.random.default_rng(1)
    m = rng.normal(0.0, 0.01, size=200)
    R = np.column_stack([0.5 * m, 1.5 * m, 1.0 * m])
    b = shrunk_betas(R, m)
    # beta* = 0.6*beta + 0.4
    assert np.allclose(b, [0.6 * 0.5 + 0.4, 0.6 * 1.5 + 0.4, 1.0], atol=1e-10)


def test_shrunk_beta_insufficient_obs_is_nan_never_guessed():
    rng = np.random.default_rng(2)
    m = rng.normal(0.0, 0.01, size=100)
    R = np.column_stack([0.8 * m, 0.8 * m])
    R[: int(100 * 0.5), 1] = np.nan  # only 50% joint obs < MIN_OBS_FRAC=0.8
    b = shrunk_betas(R, m)
    assert np.isfinite(b[0]) and np.isnan(b[1])


# ── portfolio ────────────────────────────────────────────────────────────────


def test_target_weights_beta_neutral_legs_and_gross():
    betas = {f"T{i}": 0.5 + 0.1 * i for i in range(10)}  # 0.5 .. 1.4
    sectors = {tk: "Tech" for tk in betas}
    w = target_weights(betas, sectors, n_buckets=5, gross_target=2.0, per_name_cap=1.0)
    longs = {tk: x for tk, x in w.items() if x > 0}
    shorts = {tk: x for tk, x in w.items() if x < 0}
    assert set(longs) == {"T0", "T1"} and set(shorts) == {"T8", "T9"}
    b_l = (betas["T0"] + betas["T1"]) / 2
    b_h = (betas["T8"] + betas["T9"]) / 2
    leg_long = sum(longs.values())
    leg_short = -sum(shorts.values())
    # ex-ante beta neutrality: L*bL == S*bH; gross == target (cap not binding)
    assert leg_long * b_l == pytest.approx(leg_short * b_h, rel=1e-12)
    assert leg_long + leg_short == pytest.approx(2.0, rel=1e-12)


def test_target_weights_cap_truncates_without_renormalizing():
    betas = {f"T{i}": 0.5 + 0.1 * i for i in range(10)}
    sectors = {tk: "Tech" for tk in betas}
    w = target_weights(betas, sectors, n_buckets=5, gross_target=2.0, per_name_cap=0.02)
    assert all(abs(x) <= 0.02 + 1e-15 for x in w.values())
    gross = sum(abs(x) for x in w.values())
    assert gross < 2.0  # conservative under-gross, never renormalized up


def test_target_weights_small_or_unknown_sectors_excluded():
    betas = {"A": 0.5, "B": 0.7, "C": 1.2, "D": 1.4, "U": 0.3}
    sectors = {"A": "Small", "B": "Small", "C": "Small", "D": "Small", "U": None}
    # "Small" has 4 (< MIN_SECTOR_NAMES=5) names, U has no sector → nothing trades
    assert target_weights(betas, sectors, n_buckets=5) == {}


# ── engine ────────────────────────────────────────────────────────────────────


def _engine(panel, sectors, **kw):
    defaults = dict(
        cost_model=CostModel(slippage_bps=0.0),
        beta_window=126,
        n_buckets=5,
        rebalance_days=21,
        borrow_bps=0.0,
        per_name_cap=1.0,
    )
    defaults.update(kw)
    return LowBetaBacktester(panel, sectors, **defaults)


def test_engine_profits_on_alpha_book_and_is_beta_neutralish():
    panel, sectors = _alpha_beta_panel()
    res = _engine(panel, sectors).run_rows(130, panel.n_dates - 1)
    assert res.summary["total_return"] is not None and res.summary["total_return"] > 0.0
    # ex-post aligned beta of the shrunk-beta-scaled book stays modest
    assert abs(res.summary["aligned_beta"]) < 0.5


def test_engine_costs_and_borrow_reduce_net():
    panel, sectors = _alpha_beta_panel()
    lo, hi = 130, panel.n_dates - 1
    base = _engine(panel, sectors).run_rows(lo, hi)
    costly = _engine(panel, sectors, cost_model=CostModel(slippage_bps=10.0)).run_rows(lo, hi)
    borrowed = _engine(panel, sectors, borrow_bps=500.0).run_rows(lo, hi)
    assert costly.equity_net[-1] < base.equity_net[-1]
    assert borrowed.equity_net[-1] < base.equity_net[-1]
    # gross path ignores costs/borrow entirely
    assert costly.equity_gross[-1] == pytest.approx(base.equity_gross[-1])
    assert borrowed.equity_gross[-1] == pytest.approx(base.equity_gross[-1])


def test_engine_no_lookahead_extending_panel_never_changes_past():
    panel_short, sectors = _alpha_beta_panel(T=260)
    panel_long, _ = _alpha_beta_panel(T=320)  # same seed → identical prefix
    lo, hi = 130, 259
    a = _engine(panel_short, sectors).run_rows(lo, hi)
    b = _engine(panel_long, sectors).run_rows(lo, hi)
    assert a.dates == b.dates
    assert a.equity_net == pytest.approx(b.equity_net)
    assert a.equity_gross == pytest.approx(b.equity_gross)


def test_engine_requires_prior_close_row():
    panel, sectors = _alpha_beta_panel(T=200)
    with pytest.raises(ValueError):
        _engine(panel, sectors).run_rows(0, 100)


# ── verdict + regime gate (pure) ─────────────────────────────────────────────


def test_verdict_all_pass_and_beta_gate():
    stats = {
        "net_sharpe": 0.5,
        "profit_factor": 1.2,
        "pct_positive_windows": 70.0,
        "max_drawdown": 0.05,  # analytics.metrics convention: positive magnitude
        "aligned_beta": 0.05,
    }
    v = evaluate_verdict(stats)
    assert v["go"] is True
    stats["aligned_beta"] = 0.2  # breaches |beta| < 0.15
    v2 = evaluate_verdict(stats)
    assert v2["go"] is False
    failed = [c["name"] for c in v2["checks"] if not c["passed"]]
    assert failed == ["|aligned beta vs market|"]


def test_verdict_none_actual_fails():
    v = evaluate_verdict({})
    assert v["go"] is False and all(not c["passed"] for c in v["checks"])


def test_regime_gate_labels():
    assert regime_gate(0.1)["label"] == "all-weather GO"
    assert "conditional" in regime_gate(-0.2)["label"]
    assert regime_gate(-1.0)["label"].startswith("NO-GO")
    assert "not-evaluable" in regime_gate(None)["label"]
