"""scripts/run_execution_window.py -- EXPLORATORY intraday execution-window profile (2026 H1).

Step A of the execution-cost-reduction effort: answer with DATA when in the session execution is
cheapest, to cut the ~52 bps one-way cost measured on our live GP fills (which trade as pre-market
DAY market orders at the 09:30 open). Read-only over Massive/Polygon MINUTE aggregates for the
names actually held by the live GP book (from results/live_fill_slippage.json), over a recent
6-month window. Trades-only spread proxies (Corwin-Schultz / Roll / high-low) by ET time-of-day
bucket -- proxies for COMPARING times, not exact levels (no NBBO on this plan).

NOT a registered trial; no DSR / GO-NO-GO. qualfactor/ + peadmc/ + ledger + params + all live
trading paths untouched. Reproduce:
    python scripts/run_execution_window.py --json results/execution_window_profile.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execwindow.minutecache import (  # noqa: E402
    MINUTE_CACHE_DIR,
    GuardedMinuteCache,
    MinuteFetchStopped,
    purge_empty_minute_cache,
)
from execwindow.profile import build_execution_window_profile, parse_minute_bars  # noqa: E402

REPRODUCE = "python scripts/run_execution_window.py --json results/execution_window_profile.json"
DEFAULT_JSON = "results/execution_window_profile.json"
DEFAULT_FILLS = "results/live_fill_slippage.json"
DEFAULT_START = "2026-01-01"
DEFAULT_END = "2026-06-30"


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def _gp_symbols(fills_json: str) -> list:
    """The names actually held by the live GP book = the unique symbols in the committed fills JSON."""
    with open(fills_json) as f:
        d = json.load(f)
    return sorted({r["symbol"] for r in d.get("per_fill", []) if r.get("symbol")})


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from connectors.polygon_connector import PolygonClient

    ap = argparse.ArgumentParser(description="Exploratory intraday execution-window profile (read-only, minute bars)")
    ap.add_argument("--fills", default=DEFAULT_FILLS, help="committed fills JSON -> the GP book symbols")
    ap.add_argument("--start", default=DEFAULT_START)
    ap.add_argument("--end", default=DEFAULT_END)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    symbols = _gp_symbols(args.fills)
    print(f"GP book: {len(symbols)} symbols (source: {args.fills}). Window {args.start}..{args.end}.")

    purged = purge_empty_minute_cache(MINUTE_CACHE_DIR)
    if purged:
        print(f"[execwindow-minute] purged {purged} empty/poisoned cache entries -- they will refetch")

    client = PolygonClient()
    cache = GuardedMinuteCache(client, args.start, args.end, parse_minute_bars, cache_dir=MINUTE_CACHE_DIR)

    bars_by_symbol: dict = {}
    try:
        for i, sym in enumerate(symbols, 1):
            bars = cache.fetch(sym)
            bars_by_symbol[sym] = bars if bars else []
            n = len(bars) if bars else 0
            print(f"  [{i}/{len(symbols)}] {sym:6} {n} minute bars{'' if n else '  (UNAVAILABLE)'}")
    except MinuteFetchStopped as e:
        print("\n" + "=" * 72)
        print("MINUTE-FETCH STOPPED -- clean resume-safe stop (nothing crashed).")
        print(f"  {e}")
        print(f"  cached: {cache.count_files()}/{len(symbols)} names -- rerun the SAME command to resume.")
        return 0

    payload = build_execution_window_profile(
        bars_by_symbol,
        window={"start": args.start, "end": args.end},
        source=f"massive/polygon minute aggs; GP symbols from {args.fills}",
        reproduce=REPRODUCE,
        git_commit=_git_commit(),
    )

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)

    print("\n" + "=" * 72)
    print("INTRADAY EXECUTION-WINDOW PROFILE (exploratory, off-ledger)")
    print(f"  names with data: {payload['n_symbols_with_data']}/{payload['n_symbols']}  unavailable: {payload['symbols_unavailable']}")
    print(f"  {'bucket':13} {'CS_bps':>8} {'Roll_bps':>9} {'HL_bps':>8} {'vol_share':>10} {'rvol_bps':>9}")
    for label in payload["buckets"]:
        a = payload["aggregate_by_bucket"][label]
        print(f"  {label:13} {_n(a['corwin_schultz_bps_mean']):>8} {_n(a['roll_spread_bps_mean']):>9} {_n(a['hl_range_bps_mean']):>8} {_n(a['volume_share_mean'], 3):>10} {_n(a['realized_vol_bps_mean']):>9}")
    print(f"\nCONCLUSION: {payload['conclusion']}\n\nWrote {args.json}")
    return 0


def _n(x, p: int = 1) -> str:
    return "n/a" if x is None else f"{x:.{p}f}"


if __name__ == "__main__":
    raise SystemExit(main())
