"""scripts/run_cashprof.py -- EXPLORATORY, OFF-LEDGER CbOP phase-2 study (2015+).

Runs four strategies side-by-side in IDENTICAL expanding-window quarterly folds over the
survivorship-free PIT tier1+2 universe with TOTAL-RETURN pricing and the Phase-A PIT
fundamentals panel: (1) core CbOP [HEADLINE], (2) the secondary +deferred-rev-long variant,
(3) Raw OP, (4) the FROZEN GP score (read-only import). Writes
results/cashprof_exploratory_2015plus.json with {"exploratory": true, "registered": false}.

NOT a registered trial: no frozen params, no test_ledger increment, no DSR gate, no
GO/NO-GO. NETWORK (needs EODHD_API_KEY; total-return prices reuse the warm on-disk cache;
CbOP fundamentals are fetched once and cached to data/cashprof_fundamentals.json). No
fabrication -- absent line items are counted missing.

Reproduce:
    python scripts/run_cashprof.py --json results/cashprof_exploratory_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
from scipy.stats import kurtosis, skew  # noqa: E402

from backtest.costs import CostModel  # noqa: E402
from cashprof.diagnostics import run_diagnostics  # noqa: E402
from cashprof.engine import MIN_TRAIN_QUARTERS, CbOPBacktester  # noqa: E402
from cashprof.folds import build_quarterly_folds  # noqa: E402
from cashprof.params import (  # noqa: E402
    BORROW_BPS_HEADLINE,
    MARKET_TICKER,
    SLIPPAGE_BPS,
    WINDOW_END,
    WINDOW_START,
)
from cashprof.scorers import SCORERS  # noqa: E402

REPRODUCE = "python scripts/run_cashprof.py --json results/cashprof_exploratory_2015plus.json"
DEFAULT_JSON = "results/cashprof_exploratory_2015plus.json"
SECTOR_CACHE = "data/pit_lowvol_sectors.json"
FUND_CACHE = "data/cashprof_fundamentals.json"
LOOKBACK_DAYS = 282  # matches lowvol/qualfactor so the total-return price cache is reused

DESCRIPTIVE_THRESHOLDS = {
    "clean_market_neutral_abs_beta_below": 0.10,
    "clearly_distinct_abs_spread_corr_below": 0.80,
    "partially_distinct_abs_spread_corr_range": [0.80, 0.90],
    "not_distinct_abs_spread_corr_above": 0.90,
    "note": "Descriptive exploratory bands only -- NOT registration/DSR gates.",
}


def _corr(a: list, b: list) -> float | None:
    """Pearson correlation on identical, overlapping, finite rows (a and b are aligned by
    the same fold/date index). None when < 20 usable rows or a degenerate series."""
    aa = np.asarray(a, dtype=float)
    bb = np.asarray(b, dtype=float)
    ok = np.isfinite(aa) & np.isfinite(bb)
    if int(ok.sum()) < 20:
        return None
    if float(np.std(aa[ok])) == 0.0 or float(np.std(bb[ok])) == 0.0:
        return None
    return float(np.corrcoef(aa[ok], bb[ok])[0, 1])


def _strategy_block(res) -> dict:
    r = [float(x) for x in res.daily_net_return if np.isfinite(x)]
    block = dict(res.summary)
    block["skewness"] = float(skew(r, bias=False)) if len(r) >= 8 else None
    block["kurtosis"] = float(kurtosis(r, fisher=False, bias=False)) if len(r) >= 8 else None
    block["folds"] = [
        {
            "fold": int(f["fold"]),
            "n_eligible": int(f.get("n_eligible", 0)),
            "n_long": int(f.get("n_long", 0)),
            "n_short": int(f.get("n_short", 0)),
            "net_return": f.get("net_return"),
        }
        for f in res.folds
    ]
    return block


def _conclude(head: dict, corr_op: float | None, corr_gp: float | None) -> str:
    sharpe = head.get("net_sharpe")
    beta = head.get("aligned_abs_beta")

    def _band(c):
        if c is None:
            return "undetermined (too few overlapping rows)"
        a = abs(c)
        if a < 0.80:
            return f"clearly distinct (|corr| {a:.2f} < 0.80)"
        if a <= 0.90:
            return f"partially distinct (|corr| {a:.2f} in 0.80-0.90)"
        return f"not distinct (|corr| {a:.2f} > 0.90)"

    alive = sharpe is not None and sharpe > 0.0 and beta is not None and beta < 0.10
    sh_txt = "n/a" if sharpe is None else f"{sharpe:.2f}"
    beta_txt = "n/a" if beta is None else f"{beta:.3f}"
    alive_txt = (
        "ALIVE (positive net Sharpe and aligned |beta| < 0.10)"
        if alive
        else "NOT clearly alive on these descriptive bands"
    )
    return (
        f"Core CbOP on 2015+: net Sharpe {sh_txt}, aligned |beta| {beta_txt} -> {alive_txt}. "
        f"Distinctness vs Raw OP: {_band(corr_op)}. Distinctness vs GP: {_band(corr_gp)}. "
        f"Exploratory only -- no GO/NO-GO, PASS/FAIL, or DSR verdict is implied."
    )


def run_engines(
    panel,
    sectors: dict,
    fund_panel,
    membership,
    *,
    cost_model: CostModel | None = None,
    window_start: str = WINDOW_START,
    min_train_quarters: int = MIN_TRAIN_QUARTERS,
    scorers: dict | None = None,
    winsorize_pct: tuple[float, float] | None = None,
) -> dict:
    """Run each strategy through the identical engine/folds and return {name: CbOPResult}.
    The CbOPResult already exposes the DAILY OOS rows (dates, daily_net_return,
    market_return) and per-fold metadata -- this is the read-only accessor the robustness
    study reuses, so the daily rows are never recomputed differently.

    `scorers` defaults to the phase-2 SCORERS (core/secondary/raw_op/gp); pass a custom set
    (e.g. the investment factor + comparators) without touching the phase-2 default.
    `winsorize_pct` defaults to None (NO winsorization -> phase-2 behaviour identical). No
    network."""
    cost = cost_model or CostModel(slippage_bps=SLIPPAGE_BPS)
    scorers = scorers if scorers is not None else SCORERS
    results = {}
    for name, score_fn in scorers.items():
        engine = CbOPBacktester(
            panel,
            sectors,
            fund_panel,
            score_fn,
            cost_model=cost,
            membership=membership,
            window_start=window_start,
            min_train_quarters=min_train_quarters,
            winsorize_pct=winsorize_pct,
        )
        results[name] = engine.run()
    return results


def run_study(
    panel,
    sectors: dict,
    fund_panel,
    membership,
    *,
    cost_model: CostModel | None = None,
    window_start: str = WINDOW_START,
    window_end: str = WINDOW_END,
    min_train_quarters: int = MIN_TRAIN_QUARTERS,
    git_commit: str | None = None,
    reproduce: str = REPRODUCE,
) -> tuple[dict, str]:
    """Dependency-injected core (no network): run the four strategies through identical
    folds and assemble the JSON-safe exploratory payload + a plain-language conclusion."""
    cost = cost_model or CostModel(slippage_bps=SLIPPAGE_BPS)
    universe = [tk for tk in panel.tickers if tk != MARKET_TICKER]
    _, fold_skeleton = build_quarterly_folds(panel.dates, window_start, min_train_quarters)
    rebalance_dates = [panel.dates[f["rebalance_idx"]].isoformat() for f in fold_skeleton]

    results = run_engines(
        panel,
        sectors,
        fund_panel,
        membership,
        cost_model=cost,
        window_start=window_start,
        min_train_quarters=min_train_quarters,
    )

    # Identical folds across strategies (they share the panel geometry) -- verify.
    fold_starts = {n: [f["test_start"] for f in r.folds] for n, r in results.items()}
    base = fold_starts.get("core_cbop", [])
    identical_folds = all(v == base for v in fold_starts.values())

    corr_op = _corr(results["core_cbop"].daily_net_return, results["raw_op"].daily_net_return)
    corr_gp = _corr(results["core_cbop"].daily_net_return, results["gp"].daily_net_return)
    diagnostics = run_diagnostics(fund_panel, membership, universe, rebalance_dates)
    conclusion = _conclude(results["core_cbop"].summary, corr_op, corr_gp)

    payload = {
        "exploratory": True,
        "registered": False,
        "study": "cash-based operating profitability (CbOP) phase-2, EODHD, 2015+",
        "window": {"start": window_start, "end": window_end},
        "min_train_quarters": int(min_train_quarters),
        "headline_strategy": "core_cbop",
        "identical_folds_across_strategies": bool(identical_folds),
        "n_folds": len(base),
        "cost_assumptions": {
            "slippage_bps": float(cost.slippage_bps),
            "commission_per_share": float(cost.commission_per_share),
            "commission_bps": float(cost.commission_bps),
            "borrow_bps": float(BORROW_BPS_HEADLINE),
        },
        "fold_geometry": [
            {
                k: f[k]
                for k in (
                    "fold",
                    "train_start",
                    "train_end",
                    "test_start",
                    "test_end",
                    "train_quarters",
                    "train_obs",
                    "test_obs",
                )
            }
            for f in results["core_cbop"].folds
        ],
        "strategies": {name: _strategy_block(res) for name, res in results.items()},
        "correlations": {
            "core_cbop_vs_raw_op": corr_op,
            "core_cbop_vs_gp": corr_gp,
            "note": "Pearson on identical overlapping daily long-short net-return rows.",
        },
        "coverage_diagnostics": diagnostics,
        "descriptive_thresholds": DESCRIPTIVE_THRESHOLDS,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return payload, conclusion


# ── network wiring (main) ─────────────────────────────────────────────────────


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def _load_sectors(client, tickers: list) -> dict:
    cached: dict = {}
    if os.path.exists(SECTOR_CACHE):
        with open(SECTOR_CACHE) as f:
            cached = json.load(f)
    missing = [tk for tk in tickers if tk not in cached]
    for tk in missing:
        try:
            cached[tk] = (client.get_fundamentals(tk) or {}).get("sector")
        except Exception:
            cached[tk] = None
    if missing:
        os.makedirs(os.path.dirname(SECTOR_CACHE) or ".", exist_ok=True)
        with open(SECTOR_CACHE, "w") as f:
            json.dump(cached, f, indent=0, sort_keys=True)
    return cached


def _load_fundamentals(client, tickers: list) -> dict:
    cached: dict = {}
    if os.path.exists(FUND_CACHE):
        with open(FUND_CACHE) as f:
            cached = json.load(f)
    missing = [tk for tk in tickers if tk not in cached]
    for i, tk in enumerate(missing):
        try:
            cached[tk] = client.get_fundamentals_history(tk)
        except Exception as e:  # noqa: BLE001
            print(f"  fundamentals fetch failed for {tk}: {e}", file=sys.stderr)
            cached[tk] = []
        if (i + 1) % 100 == 0:
            print(f"  fundamentals: {i + 1}/{len(missing)}", file=sys.stderr)
    if missing:  # only persist a keyed fetch (avoid keyless empty poisoning)
        if not client.api_key:
            print("  WARNING: EODHD_API_KEY unset -- not persisting empty fundamentals", file=sys.stderr)
        else:
            os.makedirs(os.path.dirname(FUND_CACHE) or ".", exist_ok=True)
            with open(FUND_CACHE, "w") as f:
                json.dump(cached, f)
    return cached


def load_study_inputs(snapshot_dir: str, start: str, end: str):
    """Build (panel, sectors, fund_panel, membership) exactly as the phase-2 study does, so
    any downstream analysis (e.g. the robustness study) reuses the IDENTICAL engine data.
    NETWORK (EODHD; warm price cache + keyed fundamentals cache)."""
    from backtest.cache import wrap_if_enabled
    from cashprof.params import PRICE_ADJUSTMENT_PRIMARY, UNIVERSE_TIERS
    from config.settings import get_settings
    from connectors.eodhd_connector import EODHDClient, EODHDPriceProvider
    from fundpanel.panel import FundamentalsPanel
    from pituniverse.membership import load_tiers
    from statarb.data_panel import build_panel

    settings = get_settings()
    membership = load_tiers(snapshot_dir, UNIVERSE_TIERS)  # survivorship-free
    names = sorted(membership.all_names())
    tickers = [*names, MARKET_TICKER]
    client = EODHDClient()
    sectors = _load_sectors(client, names)
    fund_rows = _load_fundamentals(client, names)
    fund_panel = FundamentalsPanel(fund_rows, lag_days=settings.fundamentals_reporting_lag_days)
    md = wrap_if_enabled(EODHDPriceProvider(adjustment=PRICE_ADJUSTMENT_PRIMARY))
    panel = build_panel(md, tickers, start, end, lookback_days=LOOKBACK_DAYS)
    return panel, sectors, fund_panel, membership


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR

    ap = argparse.ArgumentParser(description="Exploratory CbOP phase-2 study (2015+)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    panel, sectors, fund_panel, membership = load_study_inputs(args.snapshot_dir, args.start, args.end)

    payload, conclusion = run_study(
        panel,
        sectors,
        fund_panel,
        membership,
        window_start=args.start,
        window_end=args.end,
        git_commit=_git_commit(),
    )
    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)  # native types only; no default= needed

    head = payload["strategies"]["core_cbop"]
    print("\n" + "=" * 72)
    print("CbOP PHASE-2 EXPLORATORY STUDY (off-ledger, unregistered)")
    for name, blk in payload["strategies"].items():
        print(
            f"  {name:<16} net Sharpe {blk['net_sharpe']!s:<7} "
            f"|beta| {blk['aligned_abs_beta']!s:<7} "
            f"maxDD {blk['max_drawdown']!s:<7} turnover {blk['annualized_turnover']!s}"
        )
    print(
        f"\n  corr(core CbOP, Raw OP) = {payload['correlations']['core_cbop_vs_raw_op']}"
        f"   corr(core CbOP, GP) = {payload['correlations']['core_cbop_vs_gp']}"
    )
    print(f"\nCONCLUSION: {conclusion}")
    print(f"\nWrote {args.json}  (headline folds: {head['n_folds']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
