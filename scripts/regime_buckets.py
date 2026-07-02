"""scripts/regime_buckets.py -- CLI driver for the PRE-REGISTERED R4 regime-bucket
analyzer (analytics/regime_buckets.py). Reads a walk-forward result JSON's stitched
OOS series and reports the R4 buckets (SPY-below-200dMA gate + the 2018Q4 and 2020
crash calendar legs). Additive: reads harness OUTPUT, changes nothing in the harness.

SPY closes are pulled point-in-time via the SAME market-data service the runs use, so
run this with BACKTEST_PRICE_SOURCE=eodhd so SPY matches the replication pricing:

    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=split_only \
        venv/bin/python scripts/regime_buckets.py \
        --result results/pead_short_primary_2015_2021.json \
        --strategy pead_short --window primary --max-dd 0.25 \
        --json results/regime_buckets_pead_short_primary.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.regime_buckets import analyze  # noqa: E402
from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402


def _pick_stitched(result: dict) -> tuple[list, list]:
    """Extract (stitched_dates, stitched_equity_net) from a resmom or peadbt result."""
    dates = result.get("stitched_dates") or []
    equity = result.get("stitched_equity_net") or []
    return dates, equity


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", required=True, help="walk-forward result JSON path")
    ap.add_argument("--strategy", required=True, help="label, e.g. pead_short / resmom")
    ap.add_argument("--window", required=True, help="label, e.g. primary / secondary")
    ap.add_argument("--max-dd", type=float, default=0.25, help="per-bucket sanity verdict only")
    ap.add_argument("--json", default=None)
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    with open(args.result) as fh:
        result = json.load(fh)
    dates, equity = _pick_stitched(result)
    if len(dates) < 2 or len(equity) < 2:
        print(f"ERROR: {args.result} has no usable stitched OOS series.", file=sys.stderr)
        sys.exit(2)

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    def spy_asof(d, n):
        return md.get_closes_asof("SPY", d, n)

    res = analyze(dates, equity, spy_asof, max_dd=args.max_dd)
    res["strategy"] = args.strategy
    res["window"] = args.window
    res["result_file"] = args.result

    # ---- print, front and center ------------------------------------------------
    print(f"\n=== R4 REGIME BUCKETS: {args.strategy} [{args.window}] ===")
    print(f"stitched OOS days: {res['n_return_days']}  span: {res.get('date_span')}")
    g = res["all_weather_gate"]
    print(
        f"ALL-WEATHER GATE (R4-a): spy_below_200ma net Sharpe = "
        f"{g['spy_below_200ma_net_sharpe']} (n={g['spy_below_200ma_n_days']}) -> {g['label']}"
    )
    print("SPY-trend buckets:")
    for lab in ("spy_below_200ma", "spy_above_200ma", "unknown"):
        b = res["spy_trend_buckets"].get(lab)
        if b:
            print(
                f"  {lab:16s} n={b['n_days']:4d}  net Sharpe={b['net_sharpe']}  "
                f"PF={b['profit_factor']}  maxDD={b['max_drawdown']}"
            )
    print("Calendar legs (R4-b; leg_2020crash is LOW-N, never the sole basis):")
    for lab in ("leg_2018q4", "leg_2020crash"):
        b = res["calendar_legs"].get(lab)
        if b:
            print(
                f"  {lab:16s} n={b['n_days']:4d}  net Sharpe={b['net_sharpe']}  "
                f"mean_daily={b['mean_daily']}  maxDD={b['max_drawdown']}"
            )
        else:
            print(f"  {lab:16s} (no OOS days in leg)")

    out = args.json
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w") as fh:
            json.dump(res, fh, indent=1)
        print(f"Wrote {out}")


if __name__ == "__main__":
    main()
