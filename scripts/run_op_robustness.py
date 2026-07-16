"""scripts/run_op_robustness.py -- EXPLORATORY OP robustness gate (off-ledger, unregistered).

Reuses the EXACT phase-2 cashprof engine/folds/data and partitions the DAILY out-of-sample
long-short return rows by fold test_end into sub-period A (<= 2020), sub-period B (>= 2021),
and the 2022 bear (subset of B). Recomputes net Sharpe / aligned |beta| / max drawdown / %
positive windows per partition from the DAILY rows, for raw OP (headline) plus GP and core
CbOP for context, and evaluates the pre-declared descriptive robustness criteria
(cashprof/robustness.py). NOT a registered trial; no DSR/GO-NO-GO.

RECONCILIATION GUARD: the raw-OP full-sample recap MUST equal
results/cashprof_exploratory_2015plus.json within 1e-10, else it raises and writes NOTHING.

Reproduce:
    python scripts/run_op_robustness.py \\
        --phase2 results/cashprof_exploratory_2015plus.json \\
        --json results/cashprof_op_robustness_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cashprof.robustness import (  # noqa: E402
    CRITERIA,
    ReconciliationError,
    evaluate_op_criteria,
    reconcile_full,
    strategy_blocks,
)

REPRODUCE = (
    "python scripts/run_op_robustness.py "
    "--phase2 results/cashprof_exploratory_2015plus.json "
    "--json results/cashprof_op_robustness_2015plus.json"
)
DEFAULT_PHASE2 = "results/cashprof_exploratory_2015plus.json"
DEFAULT_JSON = "results/cashprof_op_robustness_2015plus.json"


def _n(x, p: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


def _conclude(op: dict, robust: bool, checks: dict) -> str:
    a, b = op["sub_period_A"], op["sub_period_B"]
    y, full = op["regime_2022"], op["full_sample"]
    cmp_txt = "n/a"
    if y["max_drawdown"] is not None and full["max_drawdown"] is not None:
        cmp_txt = (
            f"|2022 maxDD| {abs(y['max_drawdown']):.3f} vs 1.5x|full maxDD| "
            f"{1.5 * abs(full['max_drawdown']):.3f}"
        )
    verdict = (
        "ROBUST on 2015+ (all four descriptive criteria hold)"
        if robust
        else "FRAGILE / sample-dependent (not all descriptive criteria hold)"
    )
    return (
        f"Raw OP is {verdict}. "
        f"Sub-period A: net Sharpe {_n(a['net_sharpe'])}, aligned |beta| {_n(a['aligned_abs_beta'], 3)} "
        f"(n={a['n_days']}, folds={a['n_folds']}). "
        f"Sub-period B: net Sharpe {_n(b['net_sharpe'])}, aligned |beta| {_n(b['aligned_abs_beta'], 3)} "
        f"(n={b['n_days']}, folds={b['n_folds']}). "
        f"2022: net return {_n(y['net_return'], 4)} (above -0.15? {y['net_return'] is not None and y['net_return'] > -0.15}); "
        f"{cmp_txt} (n={y['n_days']}, folds={y['n_folds']}). "
        f"Exploratory descriptive summary only; not a registration or deployment verdict."
    )


def build_report(results: dict, phase2_json: dict, *, git_commit=None, reproduce: str = REPRODUCE):
    """Assemble the robustness payload + conclusion. RECONCILES raw-OP full-sample recap vs
    phase-2 FIRST -- raises (so the caller writes nothing) on any mismatch."""
    strategies = {name: strategy_blocks(res) for name, res in results.items()}
    reconcile_full(strategies["raw_op"]["full_sample"], phase2_json["strategies"]["raw_op"])
    robust, checks = evaluate_op_criteria(strategies["raw_op"])
    conclusion = _conclude(strategies["raw_op"], robust, checks)
    payload = {
        "exploratory": True,
        "registered": False,
        "study": "raw-OP sub-period + 2022-regime robustness (daily-row partition), 2015+",
        "partition_definitions": {
            "sub_period_A": "folds with test_end <= 2020-12-31",
            "sub_period_B": "folds with test_end >= 2021-01-01",
            "regime_2022": "folds with test_end in calendar 2022 (strict subset of B)",
        },
        "pre_declared_criteria": CRITERIA,
        "raw_op_criteria_result": {"robust": bool(robust), "checks": checks},
        "reconciliation": {
            "passed": True,
            "tolerance": 1e-10,
            "against": "results/cashprof_exploratory_2015plus.json strategies.raw_op",
        },
        "strategies": strategies,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return payload, conclusion


def _git_commit():
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR, WINDOW_END, WINDOW_START
    from scripts.run_cashprof import load_study_inputs, run_engines

    ap = argparse.ArgumentParser(description="Exploratory OP robustness gate (2015+)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--phase2", default=DEFAULT_PHASE2)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    if not os.path.exists(args.phase2):
        print(f"ERROR: phase-2 result {args.phase2} not found -- run scripts/run_cashprof.py first.")
        return 2
    with open(args.phase2) as f:
        phase2_json = json.load(f)

    panel, sectors, fund_panel, membership = load_study_inputs(args.snapshot_dir, args.start, args.end)
    results = run_engines(panel, sectors, fund_panel, membership, window_start=args.start)

    try:
        payload, conclusion = build_report(results, phase2_json, git_commit=_git_commit())
    except ReconciliationError as e:
        print(f"RECONCILIATION ERROR -- writing nothing: {e}", file=sys.stderr)
        return 3

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)  # native types only

    print("\n" + "=" * 72)
    print("OP ROBUSTNESS GATE (exploratory, off-ledger, unregistered)")
    for name, blk in payload["strategies"].items():
        a, b, y = blk["sub_period_A"], blk["sub_period_B"], blk["regime_2022"]
        print(
            f"  {name:<16} A: Sharpe {_n(a['net_sharpe'])} |b| {_n(a['aligned_abs_beta'], 3)} | "
            f"B: Sharpe {_n(b['net_sharpe'])} |b| {_n(b['aligned_abs_beta'], 3)} | "
            f"2022 ret {_n(y['net_return'], 3)} maxDD {_n(y['max_drawdown'], 3)}"
        )
    print(f"\nCONCLUSION: {conclusion}")
    print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
