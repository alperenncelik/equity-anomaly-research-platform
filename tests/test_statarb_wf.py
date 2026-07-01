"""
test_statarb_wf.py — OFFLINE statarb WALK-FORWARD tests, network-free with a
SYNTHETIC injected panel (common factor + independent mean-reverting OU residual).

Covers the invariants that make a walk-forward verdict trustworthy:
  (a) fold boundaries correct; OOS blocks disjoint and strictly AFTER their IS
      block (no leakage);
  (b) the IS-best combo is the EXACT combo evaluated out-of-sample (and the cached
      s-score replay matches a fresh engine run);
  (c) the stitched OOS curve is the concatenation (in returns space) of the per-fold
      OOS segments, for BOTH gross and net;
  (d) the pre-registered verdict maps actuals → PASS/FAIL correctly (incl. boundary
      and None cases);
  (e) a too-short tail fold is skipped and reported, never fabricated.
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
from statarb.walkforward import (
    StatArbWalkForward,
    evaluate_verdict,
    generate_folds,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── synthetic fixtures ────────────────────────────────────────────────────────


def _bdays(start: date, n: int) -> list[date]:
    out: list[date] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _ou_panel(seed: int = 0, T: int = 700, N: int = 15, phi: float = 0.85) -> Panel:
    rng = np.random.default_rng(seed)
    f = rng.normal(0.0, 0.025, T)
    betas = np.linspace(0.9, 1.1, N)
    u = np.zeros((T, N))
    for t in range(1, T):
        u[t] = phi * u[t - 1] + rng.normal(0.0, 0.02, N)
    e = np.zeros((T, N))
    e[1:] = u[1:] - u[:-1]
    r = betas[None, :] * f[:, None] + e
    r[0] = 0.0
    prices = 100.0 * np.cumprod(1.0 + r, axis=0)
    returns = np.full((T, N), np.nan)
    returns[1:] = prices[1:] / prices[:-1] - 1.0
    return Panel(
        dates=_bdays(date(2021, 1, 4), T),
        tickers=[f"T{j}" for j in range(N)],
        prices=prices,
        returns=returns,
        dropped=[],
    )


def _settings() -> Settings:
    s = Settings()
    s.statarb_gross_leverage = 1.0
    s.statarb_initial_capital = 100000.0
    s.backtest_slippage_bps = 5.0
    return s


# Small grid with a short lookback so the synthetic panel is enough.
_GRID = [
    {"lookback": 60, "n_factors": nf, "s_open": so, "s_close": sc}
    for nf in (1, 2)
    for so in (1.0, 1.5)
    for sc in (0.3, 0.5)
]
_TRAIN, _TEST, _STEP = 180, 45, 45


def _cost(s: Settings) -> CostModel:
    return CostModel(0.0, 0.0, s.backtest_slippage_bps, 0.0)


def _run_engine_window(panel, s, combo, start_idx, end_idx):
    """A FRESH engine (recomputes PCA) over the inclusive row block — the
    independent reference the cached harness must match exactly."""
    sub = Panel(
        dates=panel.dates[: end_idx + 1],
        tickers=panel.tickers,
        prices=panel.prices[: end_idx + 1],
        returns=panel.returns[: end_idx + 1],
        dropped=panel.dropped,
    )
    eng = StatArbBacktester(
        sub,
        s,
        cost_model=_cost(s),
        market_data=None,
        lookback=combo["lookback"],
        n_factors=combo["n_factors"],
        s_open=combo["s_open"],
        s_close=combo["s_close"],
        gross_leverage=s.statarb_gross_leverage,
    )
    return eng.run(panel.dates[start_idx]).summary


# ── (a) fold boundaries: disjoint OOS, strictly after IS ──────────────────────


def test_fold_boundaries_and_disjoint_oos():
    dates = _bdays(date(2021, 1, 4), 700)
    start = dates[100]
    folds, skipped = generate_folds(dates, start, train_days=252, test_days=63, step_days=63)

    ok = len(folds) >= 2
    f0 = folds[0]
    bounds0 = (
        f0.is_start_idx == 100
        and f0.is_end_idx == 351  # 100 + 252 - 1
        and f0.oos_start_idx == 352  # strictly after IS
        and f0.oos_end_idx == 414  # 352 + 63 - 1
    )
    # every OOS starts exactly one row after its IS ends; IS precedes its own OOS
    after = all(f.oos_start_idx == f.is_end_idx + 1 for f in folds)
    ordered = all(f.is_start_idx <= f.is_end_idx < f.oos_start_idx <= f.oos_end_idx for f in folds)
    # consecutive OOS blocks are contiguous + disjoint (no overlap → no leakage)
    disjoint = all(
        folds[i + 1].oos_start_idx == folds[i].oos_end_idx + 1 for i in range(len(folds) - 1)
    )
    # IS slides by exactly the step
    slides = all(
        folds[i + 1].is_start_idx == folds[i].is_start_idx + 63 for i in range(len(folds) - 1)
    )
    in_bounds = all(f.oos_end_idx <= len(dates) - 1 for f in folds)
    ok = ok and bounds0 and after and ordered and disjoint and slides and in_bounds
    check(
        "fold_boundaries_and_disjoint_oos",
        ok,
        f"folds={len(folds)} bounds0={bounds0} after={after} disjoint={disjoint}",
    )


# ── (b) IS-best combo is the one evaluated OOS (and cache == fresh engine) ─────


def test_is_best_combo_is_evaluated_oos():
    s = _settings()
    panel = _ou_panel()
    start = panel.dates[120]
    wf = StatArbWalkForward(panel, s, grid=_GRID, cost_model=_cost(s))
    res = wf.run(start, train_days=_TRAIN, test_days=_TEST, step_days=_STEP)

    ok = len(res.folds) >= 2
    detail = f"folds={len(res.folds)}"
    if ok:
        for fr in res.folds:
            f = fr.fold
            # independently recompute IS-best (max net Sharpe; ties → earliest grid)
            best_combo, best_m = None, None
            for combo in _GRID:
                m = _run_engine_window(panel, s, combo, f["is_start_idx"], f["is_end_idx"]).get(
                    "sharpe"
                )
                sortable = m if isinstance(m, (int, float)) else float("-inf")
                if best_m is None or sortable > best_m:
                    best_m, best_combo = sortable, combo
            picked = fr.best_params == best_combo
            # the cached OOS replay equals a FRESH engine run of the chosen combo
            oos = _run_engine_window(panel, s, best_combo, f["oos_start_idx"], f["oos_end_idx"])
            same_oos = _close(fr.oos.get("net_sharpe"), oos.get("sharpe")) and _close(
                fr.oos.get("gross_sharpe"), (oos.get("gross") or {}).get("sharpe")
            )
            if not (picked and same_oos):
                ok = False
                detail = f"fold={f['index']} picked={picked} same_oos={same_oos}"
                break
    check("is_best_combo_is_evaluated_oos", ok, detail)


def _close(a, b, tol=1e-9) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(a - b) < tol


# ── (c) stitched OOS = concatenation of per-fold OOS (gross AND net) ───────────


def test_stitched_oos_is_concatenation():
    s = _settings()
    panel = _ou_panel()
    start = panel.dates[120]
    wf = StatArbWalkForward(panel, s, grid=_GRID, cost_model=_cost(s))
    res = wf.run(start, train_days=_TRAIN, test_days=_TEST, step_days=_STEP)

    ok = len(res.folds) >= 2
    detail = f"folds={len(res.folds)}"
    if ok:
        exp_net, exp_gross, exp_turn = [], [], []
        for fr in res.folds:
            exp_net.extend(M.daily_return(fr.oos_equity_net).tolist())
            exp_gross.extend(M.daily_return(fr.oos_equity_gross).tolist())
            exp_turn.extend(fr.oos_turnover)

        got_net = M.daily_return(res.stitched_equity_net).tolist()
        got_gross = M.daily_return(res.stitched_equity_gross).tolist()
        net_match = len(got_net) == len(exp_net) and all(
            abs(a - b) < 1e-9 for a, b in zip(got_net, exp_net)
        )
        gross_match = len(got_gross) == len(exp_gross) and all(
            abs(a - b) < 1e-9 for a, b in zip(got_gross, exp_gross)
        )
        # recompounded from initial_capital over the concatenated net returns
        recomp = [float(s.statarb_initial_capital)]
        for r in exp_net:
            recomp.append(recomp[-1] * (1.0 + r))
        eq_match = len(recomp) == len(res.stitched_equity_net) and all(
            abs(a - b) < 1e-6 for a, b in zip(recomp, res.stitched_equity_net)
        )
        # turnover is the concatenation of every OOS rebalance day
        turn_match = _close(
            res.stitched_summary.get("avg_daily_turnover"), float(np.mean(exp_turn))
        )
        traded = (res.stitched_summary.get("n_round_trips") or 0) >= 1
        ok = net_match and gross_match and eq_match and turn_match and traded
        detail = (
            f"net={net_match} gross={gross_match} eq={eq_match} turn={turn_match} traded={traded}"
        )
    check("stitched_oos_is_concatenation", ok, detail)


# ── (d) pre-registered verdict maps actuals → PASS/FAIL ───────────────────────


def test_verdict_maps_actuals_to_pass_fail():
    passing = {
        "gross_sharpe": 0.80,
        "net_sharpe": 0.40,
        "profit_factor": 1.20,
        "pct_positive_windows": 70.0,
        "max_drawdown": 0.10,
    }
    v_pass = evaluate_verdict(passing, max_dd=0.15)
    by = {c["name"]: c for c in v_pass["checks"]}
    all_pass = v_pass["go"] is True and all(c["passed"] for c in v_pass["checks"])

    # flip net Sharpe below its threshold → that check fails, overall NO-GO
    fail_one = dict(passing, net_sharpe=0.20)
    v_fail = evaluate_verdict(fail_one, max_dd=0.15)
    by_f = {c["name"]: c for c in v_fail["checks"]}
    one_fail = (
        v_fail["go"] is False
        and by_f["OOS net Sharpe"]["passed"] is False
        and by_f["OOS gross Sharpe"]["passed"] is True
    )

    # max-drawdown boundary: equal to bound PASSES (<=), just over FAILS
    edge_ok = evaluate_verdict(dict(passing, max_drawdown=0.15), max_dd=0.15)
    edge_bad = evaluate_verdict(dict(passing, max_drawdown=0.1501), max_dd=0.15)
    dd_ok = {c["name"]: c for c in edge_ok["checks"]}["Max drawdown (net)"]["passed"] is True
    dd_bad = {c["name"]: c for c in edge_bad["checks"]}["Max drawdown (net)"]["passed"] is False

    # a None actual FAILS its check (never silently passes)
    v_none = evaluate_verdict(dict(passing, profit_factor=None), max_dd=0.15)
    none_fail = (
        v_none["go"] is False
        and {c["name"]: c for c in v_none["checks"]}["OOS profit factor"]["passed"] is False
    )

    ok = (
        all_pass
        and one_fail
        and dd_ok
        and dd_bad
        and none_fail
        and by["OOS gross Sharpe"]["threshold"] == 0.5
    )
    check(
        "verdict_maps_actuals_to_pass_fail",
        ok,
        f"all_pass={all_pass} one_fail={one_fail} dd_edge={dd_ok and dd_bad} none_fail={none_fail}",
    )


# ── (e) too-short tail fold skipped, not fabricated ───────────────────────────


def test_tail_fold_skipped_not_fabricated():
    dates = _bdays(date(2021, 1, 4), 500)
    start = dates[100]
    folds, skipped = generate_folds(dates, start, train_days=252, test_days=63, step_days=63)

    one_skip = len(skipped) >= 1
    tail = skipped[-1]
    past_end = tail.get("oos_end_idx", 0) > len(dates) - 1
    none_past = all(f.oos_end_idx <= len(dates) - 1 for f in folds)

    # a range too short for even one fold → no folds, reported skip
    short_dates = _bdays(date(2021, 1, 4), 150)
    f2, sk2 = generate_folds(short_dates, short_dates[10], train_days=252, test_days=63)
    short_ok = len(f2) == 0 and len(sk2) >= 1

    ok = one_skip and past_end and none_past and short_ok
    check(
        "tail_fold_skipped_not_fabricated",
        ok,
        f"folds={len(folds)} skipped={len(skipped)} past_end={past_end} short_ok={short_ok}",
    )


if __name__ == "__main__":
    test_fold_boundaries_and_disjoint_oos()
    test_is_best_combo_is_evaluated_oos()
    test_stitched_oos_is_concatenation()
    test_verdict_maps_actuals_to_pass_fail()
    test_tail_fold_skipped_not_fabricated()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} statarb-wf checks passed")
    sys.exit(0 if passed == len(results) else 1)
