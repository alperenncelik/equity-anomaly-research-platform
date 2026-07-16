"""test_cashprof_robustness.py -- EXPLORATORY OP robustness gate (network-free).

Synthetic CbOPResult with a KNOWN sub-period structure (alive in A, dead in B, deep 2022
daily drawdown) proving: the DAILY-row partition is correct; per-cut Sharpe/beta/maxDD are
computed from daily rows (not quarterly aggregates); the 2020/2021 boundary and 2022 window
cut correctly; A union B covers all folds, A intersect B is empty, 2022 is a subset of B;
drawdown comparisons use magnitudes; the reconciliation guard RAISES on perturbation; and
the report is JSON-safe with native numerics.
"""

import json
import sys
from datetime import date, timedelta

from analytics import metrics as M
from cashprof.engine import CbOPResult, _aligned_beta, _compound
from cashprof.robustness import (
    ReconciliationError,
    assign_folds,
    evaluate_op_criteria,
    partition_invariants,
    reconcile_full,
    strategy_blocks,
)

sys.path.insert(0, ".")
from scripts.run_op_robustness import build_report  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


K = 24  # daily rows per fold (even, so the market pattern is zero-sum within a fold)


def _weekdays_from(start: date, n: int) -> list:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _build_res(a_mean: float, b_mean: float, y2022_mean: float) -> CbOPResult:
    """A synthetic result: quarterly folds 2018-2023, K daily rows each. Net-return MEAN per
    fold is set by partition (A=year<=2020, 2022=deep, B-other); a small zigzag gives nonzero
    variance (finite Sharpe); the market pattern is zero-sum within each fold so aligned beta
    is ~0. Full-sample summary is computed with the same functions the engine uses."""
    dates, net, mkt, folds = [], [], [], []
    fnum = 0
    for year in range(2018, 2024):
        for qi in range(4):
            fnum += 1
            block = _weekdays_from(date(year, qi * 3 + 1, 1), K)
            mean = a_mean if year <= 2020 else (y2022_mean if year == 2022 else b_mean)
            blk_net = [mean + (0.0005 if i % 2 == 0 else -0.0005) for i in range(K)]
            blk_mkt = [0.001 if i < K // 2 else -0.001 for i in range(K)]  # zero-sum per fold
            folds.append(
                {
                    "fold": fnum,
                    "test_start": block[0].isoformat(),
                    "test_end": block[-1].isoformat(),
                    "net_return": _compound(blk_net),
                }
            )
            dates += [d.isoformat() for d in block]
            net += blk_net
            mkt += blk_mkt

    eq = [100_000.0]
    for r in net:
        eq.append(eq[-1] * (1.0 + r))
    equity_net = eq[1:]
    fold_rets = [f["net_return"] for f in folds]
    pos = sum(1 for r in fold_rets if r > 0.0)
    res = CbOPResult(
        dates=dates,
        equity_net=equity_net,
        daily_net_return=net,
        market_return=mkt,
        folds=folds,
    )
    res.summary = {
        "net_sharpe": M.sharpe(net),
        "aligned_beta": _aligned_beta(net, mkt),
        "aligned_abs_beta": abs(_aligned_beta(net, mkt)) if _aligned_beta(net, mkt) is not None else None,
        "max_drawdown": M.max_drawdown(equity_net),
        "pct_positive_windows": 100.0 * pos / len(fold_rets),
        "n_days": len(net),
        "n_folds": len(folds),
    }
    return res


def _phase2(res) -> dict:
    s = res.summary
    return {"strategies": {"raw_op": {k: s[k] for k in ("net_sharpe", "aligned_beta", "max_drawdown", "n_folds")}}}


# ── tests ─────────────────────────────────────────────────────────────────────


def test_fold_partition_and_set_algebra():
    res = _build_res(0.002, -0.001, -0.004)
    parts = assign_folds(res.folds)
    inv = partition_invariants(res.folds, parts)
    ok = inv["A_union_B_covers_all"] and inv["A_intersect_B_empty"] and inv["y2022_subset_of_B"]
    ok &= inv["n_folds_A"] == 12 and inv["n_folds_B"] == 12 and inv["n_folds_2022"] == 4
    # boundary: every A fold ends <= 2020-12-31, every B fold ends >= 2021-01-01
    ok &= all(f["test_end"] <= "2020-12-31" for f in parts["A"])
    ok &= all(f["test_end"] >= "2021-01-01" for f in parts["B"])
    ok &= all(f["test_end"][:4] == "2022" for f in parts["2022"])
    check("fold_partition_and_set_algebra", ok, f"A={inv['n_folds_A']} B={inv['n_folds_B']} 2022={inv['n_folds_2022']}")


def test_metrics_from_daily_rows_not_quarterly():
    # 12 folds x 24 daily rows = 288 daily obs per sub-period (NOT ~12 quarterly aggregates).
    res = _build_res(0.002, -0.001, -0.004)
    blk = strategy_blocks(res)
    a, b, y = blk["sub_period_A"], blk["sub_period_B"], blk["regime_2022"]
    ok = a["n_days"] == 288 and b["n_days"] == 288 and y["n_days"] == 96  # daily counts
    ok &= a["net_sharpe"] > 0 and b["net_sharpe"] < 0  # alive in A, dead in B
    ok &= a["aligned_abs_beta"] < 0.10 and b["aligned_abs_beta"] < 0.10  # zero-sum mkt -> ~0
    ok &= y["max_drawdown"] > 0.10  # deep 2022 drawdown (positive magnitude)
    ok &= y["net_return"] < 0  # 2022 net negative
    check("metrics_from_daily_rows_not_quarterly", ok, f"A_days={a['n_days']} A_sh={a['net_sharpe']:.2f} B_sh={b['net_sharpe']:.2f}")


def test_criteria_fragile_when_B_dead():
    res = _build_res(0.002, -0.001, -0.004)  # A alive, B dead -> c1 fails
    robust, checks = evaluate_op_criteria(strategy_blocks(res))
    ok = robust is False and checks["net_sharpe_positive_both_subperiods"] is False
    ok &= checks["aligned_abs_beta_below_0_10_both"] is True  # beta still clean
    check("criteria_fragile_when_B_dead", ok, f"checks={checks}")


def test_criteria_robust_when_both_alive_shallow_2022():
    res = _build_res(0.002, 0.0015, -0.0003)  # A & B alive, mild 2022
    blk = strategy_blocks(res)
    robust, checks = evaluate_op_criteria(blk)
    y, full = blk["regime_2022"], blk["full_sample"]
    ok = robust is True and all(checks.values())
    # magnitude drawdown comparison (never divide signed values)
    ok &= abs(y["max_drawdown"]) <= 1.5 * abs(full["max_drawdown"])
    ok &= y["net_return"] > -0.15
    check("criteria_robust_when_both_alive_shallow_2022", ok, f"checks={checks}")


def test_reconciliation_guard_raises_on_perturbation():
    res = _build_res(0.002, -0.001, -0.004)
    full = strategy_blocks(res)["full_sample"]
    reconcile_full(full, _phase2(res)["strategies"]["raw_op"])  # matches -> no raise
    # perturb the phase-2 Sharpe beyond tol -> must raise, write nothing
    bad = dict(_phase2(res)["strategies"]["raw_op"])
    bad["net_sharpe"] = (bad["net_sharpe"] or 0.0) + 1e-6
    raised = False
    try:
        reconcile_full(full, bad)
    except ReconciliationError:
        raised = True
    check("reconciliation_guard_raises_on_perturbation", raised, "")


def test_build_report_json_safe_and_no_verdict_words():
    res = _build_res(0.002, -0.001, -0.004)
    payload, conclusion = build_report(
        {"raw_op": res, "gp": res, "core_cbop": res}, _phase2(res), git_commit="abc123"
    )
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= payload["reconciliation"]["passed"] is True
    ok &= set(payload["strategies"]) == {"raw_op", "gp", "core_cbop"}
    ok &= "raw_op_criteria_result" in payload
    s = json.dumps(payload)  # JSON-safe, native numerics, no default=
    banned = ("GO/NO-GO", "GO-NO-GO", "PASS", "FAIL", "DSR", "NO-GO")
    ok &= isinstance(s, str) and not any(w in conclusion for w in banned)
    ok &= not any(w in json.dumps(payload["pre_declared_criteria"]) for w in banned)
    check("build_report_json_safe_and_no_verdict_words", ok, f"folds={payload['strategies']['raw_op']['full_sample']['n_folds']}")


if __name__ == "__main__":
    test_fold_partition_and_set_algebra()
    test_metrics_from_daily_rows_not_quarterly()
    test_criteria_fragile_when_B_dead()
    test_criteria_robust_when_both_alive_shallow_2022()
    test_reconciliation_guard_raises_on_perturbation()
    test_build_report_json_safe_and_no_verdict_words()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} cashprof-robustness checks passed")
    sys.exit(0 if passed == len(results) else 1)
