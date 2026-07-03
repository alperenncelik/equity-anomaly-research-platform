"""scripts/pead_regime_buckets.py -- R4 regime buckets for the PEAD-short HEADLINE
(market-neutral, hold 40) book. ADDITIVE: the pead-short JSON persists only summary
metrics for the market_neutral construction, so this re-runs the same walk-forward and
pulls the stitched daily series that build_short_only already computes
(_headline_dates/_headline_equity) -- no existing code is modified -- then feeds it to
the pre-registered analyzer analytics/regime_buckets.py.

A self-check asserts the reconstructed overall net Sharpe matches the run's saved
market_neutral.net_sharpe (same series). Run via the prefetch launcher for local prices:

    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=split_only \
      venv/bin/python scripts/run_prefetched.py scripts/pead_regime_buckets.py \
        --start 2015-01-01 --end 2021-12-31 --window primary \
        --expect-json results/pead_short_primary_2015_2021.json \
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
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.shortbook import DEFAULT_BORROW_BPS, build_short_only  # noqa: E402
from peadbt.walkforward import PEADWalkForward  # noqa: E402
from statarb.universe import load_universe  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--window", required=True)
    ap.add_argument("--universe-file", default="data/statarb_universe.txt")
    ap.add_argument("--hold-days", type=int, default=40, help="headline hold")
    ap.add_argument("--max-dd", type=float, default=0.25)
    ap.add_argument("--expect-json", default=None, help="pead result JSON for the self-check")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    tickers = load_universe(args.universe_file)
    client = EODHDClient()
    rows, _ = fetch_earnings(client, tickers, args.start, args.end, use_cache=True)
    events = build_events(rows, settings.pead_max_abs_surprise, args.start, args.end)
    md = wrap_if_enabled(get_market_data_service(), cache_dir=DEFAULT_CACHE_DIR, enabled=True)
    capital = float(settings.backtest_initial_capital)

    wf = PEADWalkForward(
        events=events,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark="SPY",
        grid=[{"hold_days": args.hold_days, "surprise_threshold": 0.0}],
        notional_pct=0.01,
        universe_source=os.path.basename(args.universe_file),
        universe_size=len(tickers),
    )
    res = wf.run(
        args.start, args.end, train_days=252, test_days=126, step_days=126, max_dd=args.max_dd
    )
    cons = build_short_only(
        res, wf._spy_close, wf._spy_returns, capital, DEFAULT_BORROW_BPS, args.max_dd
    )
    dates = cons["_headline_dates"]
    equity = cons["_headline_equity"]
    if len(dates) < 2:
        print("ERROR: empty market-neutral stitched series.", file=sys.stderr)
        sys.exit(2)

    def spy_asof(d, n):
        return md.get_closes_asof("SPY", d, n)

    r = analyze(dates, equity, spy_asof, max_dd=args.max_dd)
    r.update({"strategy": "pead_short", "window": args.window, "hold_days": args.hold_days})

    # -- self-check: reconstructed overall Sharpe == run's market_neutral.net_sharpe --
    run_mn = cons["market_neutral"]["net_sharpe"]
    got = r["overall"]["net_sharpe"]
    ok = (run_mn is None and got is None) or (
        run_mn is not None and got is not None and abs(run_mn - got) < 1e-9
    )
    r["self_check"] = {"run_market_neutral_net_sharpe": run_mn, "reconstructed": got, "match": ok}
    if args.expect_json and os.path.exists(args.expect_json):
        saved = json.load(open(args.expect_json))
        try:
            js = saved["by_hold"][str(args.hold_days)]["short_only"]["market_neutral"]["net_sharpe"]
            r["self_check"]["saved_json_net_sharpe"] = js
            r["self_check"]["match_saved"] = js is not None and abs(js - got) < 1e-9
        except Exception:
            pass

    print(
        f"\n=== R4 REGIME BUCKETS: pead_short [{args.window}] (market-neutral, hold {args.hold_days}) ==="
    )
    print(f"stitched OOS days: {r['n_return_days']}  span: {r.get('date_span')}")
    print(
        f"SELF-CHECK reconstructed vs run market_neutral net Sharpe: {got} vs {run_mn} -> {'OK' if ok else 'MISMATCH'}"
    )
    g = r["all_weather_gate"]
    print(
        f"ALL-WEATHER GATE (R4-a): spy_below_200ma net Sharpe = "
        f"{g['spy_below_200ma_net_sharpe']} (n={g['spy_below_200ma_n_days']}) -> {g['label']}"
    )
    for lab in ("spy_below_200ma", "spy_above_200ma"):
        b = r["spy_trend_buckets"].get(lab)
        if b:
            print(
                f"  {lab:16s} n={b['n_days']:4d} netSharpe={b['net_sharpe']} PF={b['profit_factor']} maxDD={b['max_drawdown']}"
            )
    print("Calendar legs (R4-b; leg_2020crash LOW-N, never the sole basis):")
    for lab in ("leg_2018q4", "leg_2020crash"):
        b = r["calendar_legs"].get(lab)
        print(
            f"  {lab:16s} "
            + (
                f"n={b['n_days']:4d} netSharpe={b['net_sharpe']} mean_daily={b['mean_daily']} maxDD={b['max_drawdown']}"
                if b
                else "(no OOS days in leg)"
            )
        )

    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as fh:
            json.dump(r, fh, indent=1)
        print(f"Wrote {args.json}")
    if not ok:
        print(
            "WARNING: self-check mismatch -- reconstructed series differs from the run.",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
