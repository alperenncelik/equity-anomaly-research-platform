"""scripts/run_cashprof_investment.py -- EXPLORATORY investment (asset-growth/CMA) factor.

Off-ledger, unregistered. Tests a pure investment / asset-growth factor (Cooper-Gulen-Schill
2008 / FF5 CMA / Hou-Xue-Zhang investment) on 2015+, reusing the EXACT cashprof engine,
quarterly folds, cost model, dollar+sector-neutral quintile construction, aligned-beta-on-
identical-rows, and robustness machinery -- run side-by-side with raw OP / GP / core CbOP for
context. Two questions: (1) does it have an edge on 2015+ and is it DISTINCT from profitability
(low spread correlation)? (2) does it survive the 2015-20 vs 2021-26 decay that killed the
profitability family, or decay with it?

PRE-DECLARED DIRECTION (cashprof.scorers.investment_score, INVESTMENT_SCORE_SIGN = -1): LOW
asset growth (conservative) is the LONG leg, HIGH growth (aggressive) is the SHORT leg. The
signal is winsorized 1%/99% cross-sectionally (order-preserving; does not change the rank-based
quintile book). NOT a registered trial; no DSR/GO-NO-GO.

Reproduce:
    python scripts/run_cashprof_investment.py \\
        --json results/cashprof_investment_2015plus.json \\
        --robustness-json results/cashprof_investment_robustness_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cashprof.diagnostics import total_assets_yoy_coverage  # noqa: E402
from cashprof.folds import build_quarterly_folds  # noqa: E402
from cashprof.params import (  # noqa: E402
    BORROW_BPS_HEADLINE,
    MARKET_TICKER,
    WINDOW_END,
    WINDOW_START,
)
from cashprof.robustness import CRITERIA, evaluate_op_criteria, strategy_blocks  # noqa: E402
from cashprof.scorers import (  # noqa: E402
    core_cbop_score,
    gp_score,
    investment_score,
    raw_op_score,
)
from scripts.run_cashprof import _corr, _strategy_block, run_engines  # noqa: E402

REPRODUCE = (
    "python scripts/run_cashprof_investment.py "
    "--json results/cashprof_investment_2015plus.json "
    "--robustness-json results/cashprof_investment_robustness_2015plus.json"
)
DEFAULT_JSON = "results/cashprof_investment_2015plus.json"
DEFAULT_ROBUSTNESS_JSON = "results/cashprof_investment_robustness_2015plus.json"
WINSORIZE_PCT = (0.01, 0.99)

# Investment factor headline + the SAME profitability comparators, one shared fold geometry.
INVESTMENT_SCORERS = {
    "investment": investment_score,
    "raw_op": raw_op_score,
    "gp": gp_score,
    "core_cbop": core_cbop_score,
}


def _n(x, p: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


def _band(c) -> str:
    if c is None:
        return "undetermined (too few overlapping rows)"
    a = abs(c)
    if a < 0.80:
        return f"clearly distinct (|corr| {a:.2f} < 0.80)"
    if a <= 0.90:
        return f"partially distinct (|corr| {a:.2f} in 0.80-0.90)"
    return f"not distinct (|corr| {a:.2f} > 0.90)"


def _conclude(blocks: dict, robust: bool, corr_op, corr_gp) -> str:
    full, a, b, y = (
        blocks["full_sample"],
        blocks["sub_period_A"],
        blocks["sub_period_B"],
        blocks["regime_2022"],
    )
    alive = (
        full["net_sharpe"] is not None and full["net_sharpe"] > 0.0
        and full["aligned_abs_beta"] is not None and full["aligned_abs_beta"] < 0.10
    )
    decayed = (
        a["net_sharpe"] is not None and b["net_sharpe"] is not None
        and a["net_sharpe"] > 0.5 and b["net_sharpe"] <= 0.1
    )
    return (
        f"Investment (asset-growth/CMA) factor on 2015+: full-sample net Sharpe "
        f"{_n(full['net_sharpe'])}, aligned |beta| {_n(full['aligned_abs_beta'], 3)} -> "
        f"{'ALIVE' if alive else 'NOT clearly alive'} on the descriptive bands. "
        f"Distinctness vs raw OP: {_band(corr_op)}; vs GP: {_band(corr_gp)}. "
        f"Sub-period A (<=2020) Sharpe {_n(a['net_sharpe'])} -> sub-period B (>=2021) Sharpe "
        f"{_n(b['net_sharpe'])}; 2022 net return {_n(y['net_return'], 4)}, |2022 maxDD| "
        f"{_n(abs(y['max_drawdown']) if y['max_drawdown'] is not None else None, 3)}. "
        f"{'It shows the SAME post-2020 decay as the profitability family.' if decayed else 'Sub-period behaviour: see the A/B blocks.'} "
        f"All four descriptive robustness criteria hold: {robust}. "
        f"Exploratory descriptive summary only; not a registration or deployment verdict."
    )


def run_investment_study(
    panel,
    sectors: dict,
    fund_panel,
    membership,
    *,
    cost_model=None,
    window_start: str = WINDOW_START,
    window_end: str = WINDOW_END,
    min_train_quarters: int | None = None,
    git_commit=None,
):
    """DI core (no network): run the investment factor + comparators through the identical
    engine/folds (with 1/99 winsorization), returning (run_payload, robustness_payload,
    conclusion). All JSON-safe native numerics."""
    from cashprof.engine import MIN_TRAIN_QUARTERS

    mtq = MIN_TRAIN_QUARTERS if min_train_quarters is None else min_train_quarters
    results = run_engines(
        panel,
        sectors,
        fund_panel,
        membership,
        cost_model=cost_model,
        window_start=window_start,
        min_train_quarters=mtq,
        scorers=INVESTMENT_SCORERS,
        winsorize_pct=WINSORIZE_PCT,
    )
    universe = [tk for tk in panel.tickers if tk != MARKET_TICKER]
    _, folds = build_quarterly_folds(panel.dates, window_start, mtq)
    rebalance_dates = [panel.dates[f["rebalance_idx"]].isoformat() for f in folds]
    ta_cov = total_assets_yoy_coverage(fund_panel, membership, universe, rebalance_dates)

    corr_op = _corr(results["investment"].daily_net_return, results["raw_op"].daily_net_return)
    corr_gp = _corr(results["investment"].daily_net_return, results["gp"].daily_net_return)
    correlations = {
        "investment_vs_raw_op": corr_op,
        "investment_vs_gp": corr_gp,
        "note": "Pearson on identical overlapping daily long-short net-return rows.",
    }
    cost_assumptions = {"slippage_bps": 5.0, "borrow_bps": float(BORROW_BPS_HEADLINE)}

    run_payload = {
        "exploratory": True,
        "registered": False,
        "study": "investment / asset-growth (CMA) factor, EODHD, 2015+",
        "window": {"start": window_start, "end": window_end},
        "signal": "Investment_t = (TotalAssets_t - TotalAssets_{t-4}) / TotalAssets_{t-4}",
        "pre_declared_direction": (
            "score = -Investment: LOW growth (conservative) = LONG, HIGH growth "
            "(aggressive) = SHORT (FF5 CMA / Cooper-Gulen-Schill 2008)"
        ),
        "winsorization": "1%/99% cross-sectional (order-preserving; does not alter the rank-based quintile book)",
        "total_assets_yoy_coverage": ta_cov,
        "strategies": {name: _strategy_block(res) for name, res in results.items()},
        "correlations": correlations,
        "cost_assumptions": cost_assumptions,
        "reproduce": REPRODUCE,
        "git_commit": git_commit,
    }

    inv_blocks = strategy_blocks(results["investment"])
    robust, checks = evaluate_op_criteria(inv_blocks)
    conclusion = _conclude(inv_blocks, robust, corr_op, corr_gp)
    robustness_payload = {
        "exploratory": True,
        "registered": False,
        "study": "investment (asset-growth/CMA) sub-period + 2022-regime robustness, 2015+",
        "partition_definitions": {
            "sub_period_A": "folds with test_end <= 2020-12-31",
            "sub_period_B": "folds with test_end >= 2021-01-01",
            "regime_2022": "folds with test_end in calendar 2022 (strict subset of B)",
        },
        "pre_declared_criteria": CRITERIA,
        "investment_criteria_result": {"robust": bool(robust), "checks": checks},
        "strategies": {name: strategy_blocks(res) for name, res in results.items()},
        "correlations": correlations,
        "reproduce": REPRODUCE,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return run_payload, robustness_payload, conclusion


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR
    from scripts.run_cashprof import load_study_inputs

    ap = argparse.ArgumentParser(description="Exploratory investment (asset-growth/CMA) factor")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--robustness-json", default=DEFAULT_ROBUSTNESS_JSON)
    args = ap.parse_args()

    panel, sectors, fund_panel, membership = load_study_inputs(args.snapshot_dir, args.start, args.end)
    run_payload, robustness_payload, conclusion = run_investment_study(
        panel, sectors, fund_panel, membership, window_start=args.start, window_end=args.end,
        git_commit=_git_commit(),
    )
    for path, payload in ((args.json, run_payload), (args.robustness_json, robustness_payload)):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as f:
            json.dump(payload, f, indent=1)  # native types only

    cov = run_payload["total_assets_yoy_coverage"]
    print("\n" + "=" * 72)
    print("INVESTMENT (ASSET-GROWTH / CMA) FACTOR (exploratory, off-ledger, unregistered)")
    print(f"  total_assets YoY coverage: {cov['fraction_total_assets_yoy']:.1%} ({cov['n_rows']} rows)")
    for name, blk in run_payload["strategies"].items():
        print(f"  {name:<12} net Sharpe {blk['net_sharpe']!s:<7} |beta| {blk['aligned_abs_beta']!s:<7} maxDD {blk['max_drawdown']!s}")
    print(f"\n  corr(investment, raw OP) = {run_payload['correlations']['investment_vs_raw_op']}"
          f"   corr(investment, GP) = {run_payload['correlations']['investment_vs_gp']}")
    print(f"\nCONCLUSION: {conclusion}")
    print(f"\nWrote {args.json} and {args.robustness_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
