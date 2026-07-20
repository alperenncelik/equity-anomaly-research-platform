"""scripts/run_overnight_stress.py -- EXPLORATORY stress test of the OVERNIGHT signal ONLY (2015+).

Off-ledger. The corrected microlite run made overnight the first signal in this program that BOTH
survives realistic costs AND holds across sub-periods (gross ~0.97 -> NET ~0.53, |beta| ~0.05, A
~0.58 / B ~0.49). Before a months-long intraday build, stress the SAME signal (trailing-21d mean
overnight return, weekly rebalance, LONG high / SHORT low, top-25/leg, dollar+sector-neutral -- the
definition and pre-declared direction are UNCHANGED) across four pre-declared dimensions:

  1. COST SENSITIVITY -> BREAKEVEN: flat execution cost of 15/25/40/60/80 bps (FlatBpsCostModel
     override; the real model charges ~constant ~15 bps). Report net-Sharpe-vs-cost + breakeven bps.
  2. LIQUIDITY: min-ADV filter at $100k/$1M/$5M/$25M; report net Sharpe + eligible universe size.
  3. CAPACITY: book notional $100k/$1M/$10M/$50M with ADV impact active; report where net Sharpe dies.
  4. CHARACTERISTIC-PROXY: long-vs-short leg medians ($vol / price / 21d realized vol; market cap
     unavailable from OHLCV) + spread-return correlation vs a low-vol and a small-vs-large book.

NOT a registered trial; no DSR / GO-NO-GO / PASS-FAIL; qualfactor/ + peadmc/ + ledger + params
untouched. NETWORK main reuses the microlite durable, outage-guarded, resume-safe bars cache.
Reproduce:
    python scripts/run_overnight_stress.py --json results/overnight_stress_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from microlite.engine import (  # noqa: E402
    MAX_NAMES_PER_LEG,
    MIN_ADV_DOLLARS,
    MicroLiteBacktester,
    overnight_scorer,
)
from microlite.stress import (  # noqa: E402
    FlatBpsCostModel,
    breakeven_cost_bps,
    leg_characteristics,
    lowvol_scorer,
    size_scorer,
)
from peadmc.costs import ADVCostModel  # noqa: E402
from peadmc.params import BORROW_BPS_HEADLINE  # noqa: E402
from surprise.pricecache import QuotaExhausted  # noqa: E402
from surprise.robustness import _corr, partition_daily  # noqa: E402

REPRODUCE = "python scripts/run_overnight_stress.py --json results/overnight_stress_2015plus.json"
DEFAULT_JSON = "results/overnight_stress_2015plus.json"
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"
REBALANCE_DAYS = 5  # weekly (unchanged from the microlite baseline)

COST_BPS_GRID = [15.0, 25.0, 40.0, 60.0, 80.0]
ADV_GRID = [1e5, 1e6, 5e6, 25e6]
NOTIONAL_GRID = [1e5, 1e6, 1e7, 5e7]
BASELINE_ADV = 1e5
BASELINE_NOTIONAL = 1e5


def _n(x, p: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


def _engine(panel, sectors, *, adv_cost, min_adv, capital, record_holdings=False):
    return MicroLiteBacktester(
        panel, sectors, overnight_scorer(),
        adv_cost=adv_cost, rebalance_days=REBALANCE_DAYS,
        min_adv_dollars=min_adv, max_names_per_leg=MAX_NAMES_PER_LEG,
        initial_capital=capital, record_holdings=record_holdings,
    )


def _row(res, start: str, extra: dict | None = None) -> dict:
    s = res.summary
    sub = partition_daily(res.dates, res.daily_net_return, res.market_return)
    row = {
        "net_sharpe": s["net_sharpe"],
        "gross_sharpe": s["gross_sharpe"],
        "aligned_abs_beta": s["aligned_abs_beta"],
        "annualized_turnover": s["annualized_turnover"],
        "max_drawdown": s["max_drawdown"],
        "cost_bps_of_traded": s["cost_bps_of_traded"],
        "sub_period_A_net_sharpe": sub["sub_period_A"]["net_sharpe"],
        "sub_period_B_net_sharpe": sub["sub_period_B"]["net_sharpe"],
    }
    if extra:
        row.update(extra)
    return row


def _per_name_notional(capital: float) -> float:
    return float(capital / (2.0 * MAX_NAMES_PER_LEG))  # gross_target = 1.0 -> leg = capital/2 over 25 names


def _survives(x) -> bool:
    return x is not None and x > 0.0


def run_overnight_stress_study(
    panel,
    sectors: dict,
    *,
    start: str = WINDOW_START,
    end: str = WINDOW_END,
    coverage: dict | None = None,
    git_commit=None,
    reproduce: str = REPRODUCE,
):
    """DI core (no network): run the SAME overnight signal through the identical engine across the
    four pre-declared stress grids and assemble the JSON-safe payload + a plain conclusion."""
    # ── baseline (real ADV cost, $100k min-ADV, $100k book) -- records holdings for characteristics ──
    base_res = _engine(panel, sectors, adv_cost=ADVCostModel(), min_adv=BASELINE_ADV, capital=BASELINE_NOTIONAL, record_holdings=True).run(start)
    baseline = _row(base_res, start, {"mean_eligible_universe": base_res.summary["mean_eligible_universe"]})

    # 1. COST SENSITIVITY -> BREAKEVEN (flat-bps override; baseline book/filter) ──
    cost_grid = []
    for bps in COST_BPS_GRID:
        r = _engine(panel, sectors, adv_cost=FlatBpsCostModel(bps), min_adv=BASELINE_ADV, capital=BASELINE_NOTIONAL).run(start)
        cost_grid.append(_row(r, start, {"cost_bps": float(bps)}))
    breakeven = breakeven_cost_bps([g["cost_bps"] for g in cost_grid], [g["net_sharpe"] for g in cost_grid])

    # 2. LIQUIDITY (raise the min-ADV filter; real ADV cost) ──
    liq_grid = []
    for adv in ADV_GRID:
        r = _engine(panel, sectors, adv_cost=ADVCostModel(), min_adv=adv, capital=BASELINE_NOTIONAL).run(start)
        liq_grid.append(_row(r, start, {"min_adv_dollars": float(adv), "mean_eligible_universe": r.summary["mean_eligible_universe"]}))

    # 3. CAPACITY (scale the book notional; real ADV impact active) ──
    cap_grid = []
    for cap in NOTIONAL_GRID:
        r = _engine(panel, sectors, adv_cost=ADVCostModel(), min_adv=BASELINE_ADV, capital=cap).run(start)
        cap_grid.append(_row(r, start, {"book_notional_usd": float(cap), "target_notional_per_name_usd": _per_name_notional(cap)}))

    # 4. CHARACTERISTIC-PROXY (leg characteristics + spread-return correlation vs low-vol / small-large) ──
    legs = leg_characteristics(panel, base_res.holdings, lookback=21)
    lowvol_res = MicroLiteBacktester(panel, sectors, lowvol_scorer(), adv_cost=ADVCostModel(), rebalance_days=REBALANCE_DAYS, min_adv_dollars=BASELINE_ADV, max_names_per_leg=MAX_NAMES_PER_LEG, initial_capital=BASELINE_NOTIONAL).run(start)
    size_res = MicroLiteBacktester(panel, sectors, size_scorer(), adv_cost=ADVCostModel(), rebalance_days=REBALANCE_DAYS, min_adv_dollars=BASELINE_ADV, max_names_per_leg=MAX_NAMES_PER_LEG, initial_capital=BASELINE_NOTIONAL).run(start)
    corr_lowvol = _corr(base_res.daily_net_return, lowvol_res.daily_net_return)
    corr_size = _corr(base_res.daily_net_return, size_res.daily_net_return)
    characteristic = {
        "legs": legs,
        "market_cap": "unavailable (shares outstanding are not in the OHLCV panel)",
        "spread_return_correlations": {
            "overnight_vs_low_volatility": corr_lowvol,
            "overnight_vs_small_minus_large": corr_size,
            "note": "Pearson on identical overlapping daily net long-short return rows; low |corr| supports distinctness.",
        },
    }

    conclusion = _conclude(baseline, cost_grid, breakeven, liq_grid, cap_grid, corr_lowvol, corr_size)
    payload = {
        "exploratory": True,
        "registered": False,
        "study": "overnight-signal stress test (cost breakeven / liquidity / capacity / characteristic-proxy) on daily OHLCV, 2015+",
        "signal": "overnight tendency: trailing-21d mean overnight return, weekly rebalance, LONG high / SHORT low, top-25/leg, dollar+sector-neutral (definition + direction UNCHANGED)",
        "window": {"start": start, "end": end},
        "baseline": baseline,
        "cost_sensitivity": {
            "override": "FlatBpsCostModel -- charges EXACTLY cost_bps of traded notional per fill (baseline real model ~15 bps); grid isolates how much execution cost the edge absorbs.",
            "grid": cost_grid,
            "breakeven_cost_bps": breakeven,
        },
        "liquidity": {
            "note": "min-ADV filter raised; real ADVCostModel. mean_eligible_universe = avg priceable+tradeable names per rebalance.",
            "grid": liq_grid,
        },
        "capacity": {
            "note": "book notional scaled with the real ADV sqrt-impact active (no participation cap); target_notional_per_name = notional/(2*25).",
            "grid": cap_grid,
        },
        "characteristic_proxy": characteristic,
        "cost_assumptions": {
            "baseline_model": "peadmc.costs.ADVCostModel (half-spread + sqrt-impact, ADV$ = trailing-21d median dollar volume)",
            "borrow_bps": float(BORROW_BPS_HEADLINE),
            "tier": 2,
            "min_adv_dollars_baseline": float(MIN_ADV_DOLLARS),
            "names_per_leg": MAX_NAMES_PER_LEG,
        },
        "coverage_preflight": coverage or {},
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return payload, conclusion


def _conclude(baseline, cost_grid, breakeven, liq_grid, cap_grid, corr_lowvol, corr_size) -> str:
    if breakeven is not None:
        be = f"breakeven execution cost ~{breakeven:.0f} bps of traded notional (net Sharpe crosses zero there)"
    elif cost_grid and _survives(cost_grid[-1]["net_sharpe"]):
        be = f"net Sharpe stays positive through the whole cost grid (still {_n(cost_grid[-1]['net_sharpe'])} at {cost_grid[-1]['cost_bps']:.0f} bps) -- breakeven is beyond the tested range"
    else:
        be = f"net Sharpe is already <= 0 at the cheapest {cost_grid[0]['cost_bps']:.0f} bps -- breakeven is below the tested range" if cost_grid else "cost grid empty"

    def _at(grid, key, val):
        return next((g["net_sharpe"] for g in grid if abs(g[key] - val) < 1e-6), None)

    liq_1m = _at(liq_grid, "min_adv_dollars", 1e6)
    liq_25m = _at(liq_grid, "min_adv_dollars", 25e6)
    cap_1m = _at(cap_grid, "book_notional_usd", 1e6)
    cap_50m = _at(cap_grid, "book_notional_usd", 50e6)
    liq_txt = (
        f"at $1M+ min-ADV the edge {'survives' if _survives(liq_1m) else 'does NOT survive'} "
        f"(net Sharpe {_n(liq_1m)} at $1M, {_n(liq_25m)} at $25M)"
    )
    cap_txt = (
        f"at $1M+ notional the edge {'survives' if _survives(cap_1m) else 'does NOT survive'} "
        f"(net Sharpe {_n(cap_1m)} at $1M, {_n(cap_50m)} at $50M with ADV impact)"
    )
    distinct = abs(corr_lowvol or 0.0) < 0.5 and abs(corr_size or 0.0) < 0.5
    dist_txt = (
        f"overnight looks {'DISTINCT from' if distinct else 'ENTANGLED with'} simple size/vol tilts "
        f"(spread-return corr {_n(corr_lowvol, 2)} vs low-vol, {_n(corr_size, 2)} vs small-minus-large)"
    )
    return (
        "Overnight-signal stress test (exploratory, off-ledger). "
        f"Baseline net Sharpe {_n(baseline['net_sharpe'])} (A {_n(baseline['sub_period_A_net_sharpe'])} / "
        f"B {_n(baseline['sub_period_B_net_sharpe'])}, |beta| {_n(baseline['aligned_abs_beta'], 3)}). "
        f"(i) {be}. (ii) {liq_txt}; {cap_txt}. (iii) {dist_txt}. "
        "Descriptive stress summary only; not a registration, GO/NO-GO, or deployment verdict."
    )


# ── network wiring (main) -- reuses the microlite durable, resume-safe bars cache ────────────────


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def _print_resume_progress(exc, tickers, bars_cache) -> None:
    files = bars_cache.count_files() if hasattr(bars_cache, "count_files") else "?"
    print("\n" + "=" * 72)
    print("EODHD QUOTA / OUTAGE REACHED -- clean stop for a multi-day resume (nothing crashed).")
    print(f"  {exc}")
    print(f"  daily-bars cached: {files}/{len(tickers)} names (durable, no TTL; outage-failed names left uncached)")
    print("  RERUN THE SAME COMMAND after the EODHD quota resets (midnight GMT) -- it resumes from the cache.")


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS
    from connectors.eodhd_connector import EODHDClient
    from microlite.barscache import MICROLITE_BARS_CACHE_DIR, build_guarded_bars, purge_empty_bars
    from microlite.panel import build_ohlcv_panel, coverage_preflight, fetch_all_bars
    from pituniverse.membership import load_tiers
    from scripts.run_cashprof import _load_sectors

    ap = argparse.ArgumentParser(description="Exploratory overnight-signal stress test on daily OHLCV (2015+)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    membership = load_tiers(args.snapshot_dir, UNIVERSE_TIERS)  # survivorship-free
    names = sorted(membership.all_names())
    tickers = [*names, "SPY"]
    client = EODHDClient()

    purged = purge_empty_bars(MICROLITE_BARS_CACHE_DIR)
    if purged:
        print(f"[microlite-bars] purged {purged} empty/poisoned cache entries -- they will refetch")
    lookback = (date.fromisoformat(args.end) - date.fromisoformat(args.start)).days + 400
    bars_cache = build_guarded_bars(args.end, lookback, MICROLITE_BARS_CACHE_DIR)

    try:
        bars_by_ticker = fetch_all_bars(tickers, bars_cache)
        coverage = coverage_preflight(bars_by_ticker)
        panel = build_ohlcv_panel(bars_by_ticker, tickers, market_ticker="SPY")
        sectors = _load_sectors(client, names)
        payload, conclusion = run_overnight_stress_study(
            panel, sectors, start=args.start, end=args.end, coverage=coverage, git_commit=_git_commit()
        )
    except QuotaExhausted as e:
        _print_resume_progress(e, tickers, bars_cache)
        return 0

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)

    print("\n" + "=" * 72)
    print("OVERNIGHT STRESS TEST (exploratory, off-ledger)")
    print(f"  breakeven cost: {payload['cost_sensitivity']['breakeven_cost_bps']}")
    for g in payload["liquidity"]["grid"]:
        print(f"  min-ADV ${g['min_adv_dollars']:>12,.0f}  net Sharpe {g['net_sharpe']!s:<8} universe {g['mean_eligible_universe']}")
    for g in payload["capacity"]["grid"]:
        print(f"  notional ${g['book_notional_usd']:>12,.0f}  net Sharpe {g['net_sharpe']!s:<8} ${g['target_notional_per_name_usd']:,.0f}/name")
    print(f"\nCONCLUSION: {conclusion}\n\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
