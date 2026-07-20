"""scripts/run_microlite.py -- EXPLORATORY "microstructure-lite" probe on DAILY OHLCV (2015+).

Off-ledger. Tests whether any microstructure-FLAVOURED signal computable from DAILY OHLCV (no
minute data, no Polygon plan upgrade) survives realistic costs on 2015+ -- the cheap gate that
decides whether the full intraday build (months of infra + a recurring Polygon plan upgrade) is
justified. Three signals, each pre-declared: overnight tendency (LONG high-overnight), short-term
reversal (LONG losers), Amihud illiquidity (LONG illiquid). Dollar- + sector-neutral quintile
books; the REALISTIC ADV cost model (peadmc.costs) is THE gate -- gross AND net are reported.

NOT a registered trial; no DSR / GO-NO-GO; qualfactor/ + peadmc/ + ledger + params untouched.
NETWORK main (EODHD bars via a DURABLE, outage-guarded, resume-safe cache -- rerun daily after
the midnight-GMT quota reset until it completes). Reproduce:
    python scripts/run_microlite.py --json results/microstructure_lite_2015plus.json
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
    amihud_scorer,
    overnight_scorer,
    reversal_scorer,
)
from microlite.signals import AMIHUD_LONG, OVERNIGHT_LONG, REVERSAL_LONG  # noqa: E402
from peadmc.costs import ADVCostModel  # noqa: E402
from peadmc.params import BORROW_BPS_HEADLINE  # noqa: E402
from surprise.pricecache import QuotaExhausted  # noqa: E402
from surprise.robustness import _corr, partition_daily  # noqa: E402

REPRODUCE = "python scripts/run_microlite.py --json results/microstructure_lite_2015plus.json"
DEFAULT_JSON = "results/microstructure_lite_2015plus.json"
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"

# (name, scorer, rebalance_days [weekly=5 / monthly=21], pre-declared direction).
SIGNAL_SPECS = [
    ("overnight", overnight_scorer(), 5, f"LONG {OVERNIGHT_LONG} / SHORT low-overnight (weekly)"),
    ("reversal", reversal_scorer(), 5, f"LONG {REVERSAL_LONG} / SHORT winners (weekly)"),
    ("amihud", amihud_scorer(), 21, f"LONG {AMIHUD_LONG} / SHORT liquid (monthly)"),
]


def _n(x, p: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


def _strategy_block(res) -> dict:
    block = dict(res.summary)
    block["sub_period"] = partition_daily(res.dates, res.daily_net_return, res.market_return)
    block["exposures_per_rebalance"] = res.exposures  # long$/short$/gross$/net$ + counts per rebalance
    return block


def _survives(block: dict) -> bool:
    s = block.get("net_sharpe")
    b = block.get("aligned_abs_beta")
    a = block["sub_period"]["sub_period_A"]["net_sharpe"]
    bb = block["sub_period"]["sub_period_B"]["net_sharpe"]
    return (
        s is not None and s > 0.0 and b is not None and b < 0.10
        and a is not None and a > 0.0 and bb is not None and bb > 0.0
    )


def _conclude(strategies: dict) -> str:
    survivors = [name for name, blk in strategies.items() if _survives(blk)]
    parts = []
    for name, blk in strategies.items():
        parts.append(
            f"{name}: gross {_n(blk['gross_sharpe'])} -> NET {_n(blk['net_sharpe'])} "
            f"(|beta| {_n(blk['aligned_abs_beta'], 3)}, turnover {_n(blk['annualized_turnover'], 1)}x, "
            f"A {_n(blk['sub_period']['sub_period_A']['net_sharpe'])} / B {_n(blk['sub_period']['sub_period_B']['net_sharpe'])})"
        )
    if survivors:
        tail = (
            f"{', '.join(survivors)} survive(s) realistic costs (net Sharpe > 0, aligned |beta| < 0.10) "
            "AND hold across both sub-periods -- this JUSTIFIES a deeper intraday build (Polygon plan "
            "upgrade + minute-data infra)."
        )
    else:
        tail = (
            "NONE survive realistic costs and hold across A/B -- the microstructure dimension looks "
            "THIN at daily granularity, so a Polygon-upgrade intraday build is NOT justified on this "
            "evidence."
        )
    return (
        "Microstructure-lite on daily OHLCV, 2015+ (gross vs NET after realistic ADV costs). "
        + " | ".join(parts)
        + ". "
        + tail
        + " Exploratory descriptive summary only; not a registration or deployment verdict."
    )


def run_microlite_study(
    panel,
    sectors: dict,
    *,
    adv_cost=None,
    start: str = WINDOW_START,
    end: str = WINDOW_END,
    coverage: dict | None = None,
    git_commit=None,
    reproduce: str = REPRODUCE,
):
    """DI core (no network): run the three signals through the identical engine (ADV costs) and
    assemble the JSON-safe payload + conclusion."""
    cost = adv_cost or ADVCostModel()
    results = {}
    for name, scorer, rebalance_days, _direction in SIGNAL_SPECS:
        eng = MicroLiteBacktester(panel, sectors, scorer, adv_cost=cost, rebalance_days=rebalance_days)
        results[name] = eng.run(start)

    strategies = {name: _strategy_block(res) for name, res in results.items()}
    nr = {n: r.daily_net_return for n, r in results.items()}
    correlations = {
        "overnight_vs_reversal": _corr(nr["overnight"], nr["reversal"]),
        "overnight_vs_amihud": _corr(nr["overnight"], nr["amihud"]),
        "reversal_vs_amihud": _corr(nr["reversal"], nr["amihud"]),
        "note": "Pearson on identical overlapping daily long-short net-return rows.",
    }
    conclusion = _conclude(strategies)
    payload = {
        "exploratory": True,
        "registered": False,
        "study": "microstructure-lite (overnight / reversal / illiquidity) on daily OHLCV, 2015+",
        "window": {"start": start, "end": end},
        "signals": {name: direction for name, _s, _rd, direction in SIGNAL_SPECS},
        "cost_assumptions": {
            "model": "peadmc.costs.ADVCostModel (half-spread + sqrt-impact on traded notional, ADV$ = trailing-21d median dollar volume)",
            "borrow_bps": float(BORROW_BPS_HEADLINE),
            "tier": 2,
            "note": "sqrt-impact is the cost gate; names below min_adv_dollars are excluded so participation (order/ADV$) cannot explode.",
        },
        "position_sizing": {
            "names_per_leg_cap": MAX_NAMES_PER_LEG,
            "min_adv_dollars": float(MIN_ADV_DOLLARS),
            "target_notional_per_name_usd": float(100_000.0 / (2.0 * MAX_NAMES_PER_LEG)),
            "rationale": (
                "Top-N-per-leg by |z|, equal-weighted dollar-neutral (mirrors the live GP book) for a "
                "tradeable $100k book; holding the whole quintile (~hundreds of names at ~$100 each) is "
                "economically meaningless and degenerates the ADV cost model."
            ),
        },
        "bad_data_rejections_by_year": dict(getattr(panel, "bad_data_by_year", {}) or {}),
        "coverage_preflight": coverage or {},
        "strategies": strategies,
        "pairwise_spread_correlations": correlations,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return payload, conclusion


# ── network wiring (main) ─────────────────────────────────────────────────────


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
    print("  RERUN THE SAME COMMAND after the EODHD quota resets (midnight GMT) -- it resumes from the")
    print("  cache and fetches only what is missing, until the study completes and writes the JSON.")


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS
    from connectors.eodhd_connector import EODHDClient
    from microlite.barscache import MICROLITE_BARS_CACHE_DIR, build_guarded_bars, purge_empty_bars
    from microlite.panel import build_ohlcv_panel, coverage_preflight, fetch_all_bars
    from pituniverse.membership import load_tiers
    from scripts.run_cashprof import _load_sectors

    ap = argparse.ArgumentParser(description="Exploratory microstructure-lite probe on daily OHLCV (2015+)")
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
    # full daily history to `end`, with a buffer before `start` for the trailing-window warmup.
    lookback = (date.fromisoformat(args.end) - date.fromisoformat(args.start)).days + 400
    bars_cache = build_guarded_bars(args.end, lookback, MICROLITE_BARS_CACHE_DIR)

    try:
        bars_by_ticker = fetch_all_bars(tickers, bars_cache)
        coverage = coverage_preflight(bars_by_ticker)
        panel = build_ohlcv_panel(bars_by_ticker, tickers, market_ticker="SPY")
        sectors = _load_sectors(client, names)
        payload, conclusion = run_microlite_study(
            panel, sectors, start=args.start, end=args.end, coverage=coverage, git_commit=_git_commit()
        )
    except QuotaExhausted as e:
        _print_resume_progress(e, tickers, bars_cache)
        return 0

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)

    print("\n" + "=" * 72)
    print("MICROSTRUCTURE-LITE (exploratory, off-ledger)")
    for name, blk in payload["strategies"].items():
        print(f"  {name:<10} gross {blk['gross_sharpe']!s:<7} -> NET {blk['net_sharpe']!s:<7} |beta| {blk['aligned_abs_beta']!s}")
    print(f"\nCONCLUSION: {conclusion}\n\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
