"""tests/test_resmom.py -- network-free tests for the resmom (H2 residual
momentum) package.

Covers, with known-answer synthetic data:
  * ex-self sector index construction (self exclusion, NaN handling);
  * residual-momentum scoring (exact known-answer via an orthogonalized
    residual; alpha KEPT in the residual; raw variant; insufficient-obs and
    degenerate-std exclusions; formation-row arithmetic);
  * target-weight construction (DOLLAR neutrality of the legs, sector
    minimums, per-name cap truncation WITHOUT renormalization);
  * engine accounting (profitable momentum book, costs/borrow reduce net
    only, no-look-ahead invariant, prior-close requirement);
  * pure verdict incl. the momentum-crash tripwire, worst-calendar-month and
    beta-sign helpers, regime-gate mapping.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from backtest.costs import CostModel
from resmom.engine import ResMomBacktester
from resmom.portfolio import target_weights
from resmom.signal import formation_rows, residual_momentum_scores, sector_index_ex_self
from resmom.walkforward import (
    beta_sign_constant,
    evaluate_verdict,
    regime_gate,
    worst_calendar_month,
)
from statarb.data_panel import Panel

# -- synthetic panel helpers ----------------------------------------------------


def _bdays(n: int, start: date = date(2023, 1, 2)) -> list[date]:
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
    return Panel(dates=_bdays(T), tickers=list(tickers), prices=prices, returns=rets, dropped=[])


def _mom_panel(
    T: int = 600,
    n_win: int = 10,
    n_los: int = 10,
    alpha: float = 0.002,
    seed: int = 11,
) -> tuple[Panel, dict[str, str]]:
    """One sector: n_win names with +alpha/day idiosyncratic drift, n_los with
    -alpha/day, all beta-1 to SPY, plus idiosyncratic noise. Residual momentum
    should long the winners and short the losers -- and keep profiting because
    the drift persists."""
    # draw at a fixed master length and slice, so panels of different T share
    # an identical prefix (the no-look-ahead test depends on this)
    t_max = max(T, 600)
    rng = np.random.default_rng(seed)
    mkt = rng.normal(0.0, 0.01, size=t_max)[:T]
    n = n_win + n_los
    eps = rng.normal(0.0, 0.004, size=(t_max, n))[:T, :]
    cols, names = [], []
    for i in range(n_win):
        cols.append(mkt + alpha + eps[:, i])
        names.append(f"WIN{i}")
    for i in range(n_los):
        cols.append(mkt - alpha + eps[:, n_win + i])
        names.append(f"LOS{i}")
    cols.append(mkt)
    names.append("SPY")
    R = np.column_stack(cols)
    R[0, :] = 0.0
    panel = _panel_from_returns(R, names)
    sectors = {tk: "Tech" for tk in names if tk != "SPY"}
    return panel, sectors


# -- sector index -----------------------------------------------------------------


def test_sector_index_excludes_self_and_handles_nan():
    R = np.array(
        [
            [0.01, 0.03, 0.05],
            [0.02, np.nan, 0.04],
        ]
    )
    idx = sector_index_ex_self(R, ["Tech", "Tech", "Tech"])
    # col 0 ex-self = mean of cols 1,2
    assert idx[0, 0] == pytest.approx((0.03 + 0.05) / 2)
    # col 1 NaN on row 1 does not stop its peers' index; col 1's own index
    # is the mean of its finite peers
    assert idx[1, 1] == pytest.approx((0.02 + 0.04) / 2)
    # col 0 on row 1: peer 1 is NaN -> mean over the remaining peer only
    assert idx[1, 0] == pytest.approx(0.04)


def test_sector_index_requires_a_peer():
    R = np.array([[0.01, 0.02]])
    idx = sector_index_ex_self(R, ["Solo", "Other"])
    assert np.isnan(idx).all()  # 1-name sectors have no ex-self index


# -- formation rows -----------------------------------------------------------------


def test_formation_rows_12_2_and_6_1():
    assert formation_rows(252, 12, 2) == (0, 231)  # skips the most recent month
    assert formation_rows(252, 6, 1) == (126, 252)  # ends at t, no skip
    with pytest.raises(ValueError):
        formation_rows(200, 12, 2)  # window too short
    with pytest.raises(ValueError):
        formation_rows(252, 2, 12)  # inverted


# -- scoring -----------------------------------------------------------------------


def _orthogonal_residual(X: np.ndarray, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    e0 = rng.normal(0.0, 0.005, size=X.shape[0])
    coef, *_ = np.linalg.lstsq(X, e0, rcond=None)
    return e0 - X @ coef


def test_residual_score_known_answer_alpha_kept():
    T = 252
    rng = np.random.default_rng(1)
    m = rng.normal(0.0, 0.01, size=T)
    b_ret = rng.normal(0.0, 0.012, size=T)  # the single sector peer
    X = np.column_stack([np.ones(T), m, b_ret])
    e = _orthogonal_residual(X)
    alpha = 0.0015
    a_ret = alpha + 0.8 * m + 0.5 * b_ret + e
    R = np.column_stack([a_ret, b_ret])

    scores = residual_momentum_scores(R, m, ["Tech", "Tech"], 12, 2)
    # OLS recovers (alpha, 0.8, 0.5) exactly (e is orthogonal to X), and the
    # residual KEEPS the alpha: resid = alpha + e
    resid = alpha + e
    lo, hi = formation_rows(T, 12, 2)
    ef = resid[lo:hi]
    expected = ef.sum() / np.std(ef, ddof=1)
    assert scores[0] == pytest.approx(expected, rel=1e-9)


def test_residual_score_alpha_drives_the_ranking():
    # Identical noise/market loading, opposite alphas -> opposite-signed
    # scores. With the intercept wrongly subtracted both would be ~0.
    T = 252
    rng = np.random.default_rng(2)
    m = rng.normal(0.0, 0.01, size=T)
    peers = rng.normal(0.0, 0.01, size=(T, 2))
    X = np.column_stack([np.ones(T), m])
    e1 = _orthogonal_residual(np.column_stack([X, peers[:, 0]]), seed=5)
    e2 = _orthogonal_residual(np.column_stack([X, peers[:, 1]]), seed=6)
    up = 0.002 + m + e1
    dn = -0.002 + m + e2
    R = np.column_stack([up, dn, peers])
    scores = residual_momentum_scores(R, m, ["Tech"] * 4, 12, 2)
    assert scores[0] > 0.0 > scores[1]
    assert scores[0] > scores[1] + 5.0  # clearly separated, not noise


def test_raw_score_known_answer():
    T = 252
    rng = np.random.default_rng(4)
    m = rng.normal(0.0, 0.01, size=T)
    r = rng.normal(0.0005, 0.01, size=T)
    R = np.column_stack([r, rng.normal(0.0, 0.01, size=T)])
    scores = residual_momentum_scores(R, m, ["Tech", "Tech"], 6, 1, residualize=False)
    lo, hi = formation_rows(T, 6, 1)
    expected = r[lo:hi].sum() / np.std(r[lo:hi], ddof=1)
    assert scores[0] == pytest.approx(expected, rel=1e-9)


def test_score_insufficient_obs_is_nan_never_guessed():
    T = 252
    rng = np.random.default_rng(5)
    m = rng.normal(0.0, 0.01, size=T)
    good = 0.5 * m + rng.normal(0.0, 0.005, size=T)
    holey = good.copy()
    holey[: int(T * 0.5)] = np.nan  # 50% obs < MIN_OBS_FRAC=0.8
    R = np.column_stack([good, holey, rng.normal(0.0, 0.01, size=T)])
    scores = residual_momentum_scores(R, m, ["Tech"] * 3, 12, 2)
    assert np.isfinite(scores[0]) and np.isnan(scores[1])


def test_score_degenerate_residual_std_is_nan():
    # A name EXACTLY linear in market + sector has ~zero residual dispersion;
    # the score must be excluded, never a divide-by-tiny artifact.
    T = 252
    rng = np.random.default_rng(6)
    m = rng.normal(0.0, 0.01, size=T)
    b_ret = rng.normal(0.0, 0.01, size=T)
    a_ret = 0.001 + 0.5 * m + 0.3 * b_ret
    R = np.column_stack([a_ret, b_ret])
    scores = residual_momentum_scores(R, m, ["Tech", "Tech"], 12, 2)
    assert np.isnan(scores[0])


def test_score_unknown_sector_is_nan():
    T = 252
    rng = np.random.default_rng(7)
    m = rng.normal(0.0, 0.01, size=T)
    R = np.column_stack([0.5 * m + rng.normal(0.0, 0.005, size=T)])
    scores = residual_momentum_scores(R, m, [None], 12, 2)
    assert np.isnan(scores[0])


# -- portfolio ---------------------------------------------------------------------


def test_target_weights_dollar_neutral_legs_and_gross():
    scores = {f"T{i}": float(i) for i in range(10)}  # 0 .. 9
    sectors = {tk: "Tech" for tk in scores}
    w = target_weights(scores, sectors, n_buckets=5, gross_target=2.0, per_name_cap=1.0)
    longs = {tk: x for tk, x in w.items() if x > 0}
    shorts = {tk: x for tk, x in w.items() if x < 0}
    assert set(longs) == {"T8", "T9"} and set(shorts) == {"T0", "T1"}  # top long, bottom short
    # DOLLAR neutrality: legs match, gross == target (cap not binding)
    assert sum(longs.values()) == pytest.approx(1.0, rel=1e-12)
    assert sum(shorts.values()) == pytest.approx(-1.0, rel=1e-12)
    assert sum(w.values()) == pytest.approx(0.0, abs=1e-12)


def test_target_weights_cap_truncates_without_renormalizing():
    scores = {f"T{i}": float(i) for i in range(10)}
    sectors = {tk: "Tech" for tk in scores}
    w = target_weights(scores, sectors, n_buckets=5, gross_target=2.0, per_name_cap=0.02)
    assert all(abs(x) <= 0.02 + 1e-15 for x in w.values())
    gross = sum(abs(x) for x in w.values())
    assert gross < 2.0  # conservative under-gross, never renormalized up


def test_target_weights_small_or_unknown_sectors_excluded():
    scores = {"A": 1.0, "B": 2.0, "C": 3.0, "D": 4.0, "U": 5.0}
    sectors = {"A": "Small", "B": "Small", "C": "Small", "D": "Small", "U": None}
    # "Small" has 4 (< MIN_SECTOR_NAMES=5) names, U has no sector -> nothing trades
    assert target_weights(scores, sectors, n_buckets=5) == {}


# -- engine ------------------------------------------------------------------------


def _engine(panel, sectors, **kw):
    defaults = dict(
        cost_model=CostModel(slippage_bps=0.0),
        form_start_m=12,
        form_end_m=2,
        n_buckets=5,
        rebalance_days=21,
        borrow_bps=0.0,
        per_name_cap=1.0,
    )
    defaults.update(kw)
    return ResMomBacktester(panel, sectors, **defaults)


def test_engine_profits_on_persistent_idio_drift_and_stays_market_neutral():
    panel, sectors = _mom_panel()
    res = _engine(panel, sectors).run_rows(260, panel.n_dates - 1)
    assert res.summary["total_return"] is not None and res.summary["total_return"] > 0.0
    # dollar-neutral equal-beta book -> aligned beta ~ 0
    assert abs(res.summary["aligned_beta"]) < 0.3


def test_engine_costs_and_borrow_reduce_net():
    panel, sectors = _mom_panel()
    lo, hi = 260, panel.n_dates - 1
    base = _engine(panel, sectors).run_rows(lo, hi)
    costly = _engine(panel, sectors, cost_model=CostModel(slippage_bps=10.0)).run_rows(lo, hi)
    borrowed = _engine(panel, sectors, borrow_bps=500.0).run_rows(lo, hi)
    assert costly.equity_net[-1] < base.equity_net[-1]
    assert borrowed.equity_net[-1] < base.equity_net[-1]
    # gross path ignores costs/borrow entirely
    assert costly.equity_gross[-1] == pytest.approx(base.equity_gross[-1])
    assert borrowed.equity_gross[-1] == pytest.approx(base.equity_gross[-1])


def test_engine_no_lookahead_extending_panel_never_changes_past():
    panel_short, sectors = _mom_panel(T=460)
    panel_long, _ = _mom_panel(T=600)  # same seed -> identical prefix
    lo, hi = 260, 459
    a = _engine(panel_short, sectors).run_rows(lo, hi)
    b = _engine(panel_long, sectors).run_rows(lo, hi)
    assert a.dates == b.dates
    assert a.equity_net == pytest.approx(b.equity_net)
    assert a.equity_gross == pytest.approx(b.equity_gross)


def test_engine_raw_flag_changes_the_book():
    panel, sectors = _mom_panel()
    lo, hi = 260, panel.n_dates - 1
    resid = _engine(panel, sectors).run_rows(lo, hi)
    raw = _engine(panel, sectors, residualize=False).run_rows(lo, hi)
    assert raw.summary["config"]["residualize"] is False
    assert resid.equity_net != raw.equity_net  # genuinely different signal


def test_engine_requires_prior_close_row():
    panel, sectors = _mom_panel(T=460)
    with pytest.raises(ValueError):
        _engine(panel, sectors).run_rows(0, 300)


# -- pure helpers -------------------------------------------------------------------


def test_worst_calendar_month_known_answer():
    dates = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    rets = [0.01, 0.01, -0.05, -0.06]
    feb = (1 - 0.05) * (1 - 0.06) - 1.0
    assert worst_calendar_month(dates, rets) == pytest.approx(feb)
    assert worst_calendar_month([], []) is None
    assert worst_calendar_month(["2024-01-01"], [0.01, 0.02]) is None  # length mismatch


def test_beta_sign_constant_flags_the_h1_leak_signature():
    assert beta_sign_constant([-0.1, -0.3, -0.2]) is True
    assert beta_sign_constant([0.1, 0.3]) is True
    assert beta_sign_constant([0.1, -0.2, 0.3]) is False
    assert beta_sign_constant([None, -0.1]) is False  # one finite value proves nothing
    assert beta_sign_constant([]) is False


# -- verdict + regime gate (pure) -----------------------------------------------------


def _passing_stats() -> dict:
    return {
        "net_sharpe": 0.5,
        "profit_factor": 1.2,
        "pct_positive_windows": 70.0,
        "max_drawdown": 0.05,  # analytics.metrics convention: positive magnitude
        "aligned_beta": 0.05,
        "worst_oos_month_return": -0.03,
    }


def test_verdict_all_pass_and_beta_gate():
    v = evaluate_verdict(_passing_stats())
    assert v["go"] is True
    stats = _passing_stats()
    stats["aligned_beta"] = 0.2  # breaches |beta| < 0.15
    v2 = evaluate_verdict(stats)
    assert v2["go"] is False
    failed = [c["name"] for c in v2["checks"] if not c["passed"]]
    assert failed == ["|aligned beta vs market|"]


def test_verdict_momentum_crash_tripwire():
    stats = _passing_stats()
    stats["worst_oos_month_return"] = -0.09  # one crash month kills the GO
    v = evaluate_verdict(stats)
    assert v["go"] is False
    failed = [c["name"] for c in v["checks"] if not c["passed"]]
    assert failed == ["Worst OOS month (crash tripwire)"]
    # exactly at the bound is NOT strictly above it -> fail
    stats["worst_oos_month_return"] = -0.08
    assert evaluate_verdict(stats)["go"] is False


def test_verdict_none_actual_fails():
    v = evaluate_verdict({})
    assert v["go"] is False and all(not c["passed"] for c in v["checks"])
    assert len(v["checks"]) == 6  # 3 thresholds + maxDD + beta gate + tripwire


def test_regime_gate_labels():
    assert regime_gate(0.1)["label"] == "all-weather GO"
    assert "conditional" in regime_gate(-0.2)["label"]
    assert regime_gate(-1.0)["label"].startswith("NO-GO")
    assert "not-evaluable" in regime_gate(None)["label"]
