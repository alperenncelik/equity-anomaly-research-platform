"""scripts/backtest_pead_short_pit.py -- survivorship-delta experiment driver
(docs/research/survivorship-delta-experiment-2026-07.md). Runs the section-4/10 PEAD-short book
UNCHANGED, but gates each earnings event through the PIT-membership arm: an event is
tradeable iff its name is in the snapshot EFFECTIVE for the event's date (no look-ahead).

Config is fixed (section 4/10): market-neutral hold 40 headline / 60 reported, threshold 0.0,
notional 0.01, borrow 50 bps, SPY hedge, WF train252/test126/step126. Reports the
pre-registered verdict + R4 regime buckets (analytics/regime_buckets.py, hold-40 headline) +
survivorship-channel instrumentation (short P&L on eventually-delisted names). Run via the
prefetch launcher (EODHD split_only prices):

    BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/run_prefetched.py \
      scripts/backtest_pead_short_pit.py --arm S --window primary \
      --start 2015-01-01 --end 2021-12-31 --json results/pit_pead_short_S_primary.json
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
from pituniverse.membership import load_arm  # noqa: E402

SYMBOLS_FULL = "data/eodhd_symbols_us_full.json"


def _delisted_set() -> set:
    meta = json.load(open(SYMBOLS_FULL))
    return {c for c, r in meta.items() if r.get("delisted")}


def _run_hold(events, settings, cost, md, hold, capital, start, end) -> dict:
    wf = PEADWalkForward(
        events=events,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark="SPY",
        grid=[{"hold_days": hold, "surprise_threshold": 0.0}],
        notional_pct=0.01,
        universe_source="pit",
        universe_size=0,
    )
    res = wf.run(start, end, train_days=252, test_days=126, step_days=126, max_dd=0.25)
    cons = build_short_only(res, wf._spy_close, wf._spy_returns, capital, DEFAULT_BORROW_BPS, 0.25)
    return {"wf": wf, "res": res, "cons": cons}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True, choices=("S", "B", "D"))
    ap.add_argument("--window", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--snapshot-dir", default="data/universes")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    capital = float(settings.backtest_initial_capital)
    arm = load_arm(args.snapshot_dir, args.arm)
    candidates = sorted(arm.all_names())
    print(f"Arm {args.arm}: {len(candidates)} candidate names", file=sys.stderr)

    client = EODHDClient()
    # Fetch earnings once for the FULL data span (both windows reuse the same cache key);
    # build_events filters to the run's window.
    rows, fstats = fetch_earnings(client, candidates, "2015-01-01", "2026-06-30", use_cache=True)
    events_all = build_events(rows, settings.pead_max_abs_surprise, args.start, args.end)
    # PIT gate: keep an event iff its name is a member effective for the event's report date.
    events = [e for e in events_all if arm.is_member(e.ticker, str(e.report_date)[:10])]
    print(
        f"earnings: {fstats['misses']} network / {fstats['hits']} cached | "
        f"events {len(events)}/{len(events_all)} pass the PIT gate",
        file=sys.stderr,
    )

    md = wrap_if_enabled(get_market_data_service(), cache_dir=DEFAULT_CACHE_DIR, enabled=True)

    out = {
        "arm": args.arm,
        "window": args.window,
        "start": args.start,
        "end": args.end,
        "n_candidate_names": len(candidates),
        "n_events_gated": len(events),
        "n_events_pre_gate": len(events_all),
        "by_hold": {},
    }
    delisted = _delisted_set()
    runs = {}
    for hold in (40, 60):
        r = _run_hold(events, settings, cost, md, hold, capital, args.start, args.end)
        runs[hold] = r
        mn = r["cons"]["market_neutral"]
        out["by_hold"][str(hold)] = {
            "market_neutral": mn,
            "verdict_go": r["cons"]["verdict"].get("go"),
            "n_short_trades": r["cons"]["n_short_trades"],
        }

    # -- R4 regime buckets on the headline (hold 40) market-neutral stitched series ------
    cons40 = runs[40]["cons"]
    dates, equity = cons40["_headline_dates"], cons40["_headline_equity"]
    if len(dates) >= 2:

        def spy_asof(d, n):
            return md.get_closes_asof("SPY", d, n)

        out["regime_hold40"] = analyze(dates, equity, spy_asof, max_dd=0.25)

    # -- survivorship-channel instrumentation (hold 40) ---------------------------------
    n_trips = n_trips_del = 0
    pnl_total = pnl_del = 0.0
    for fr in runs[40]["res"].folds:
        for t in fr.short_round_trips:
            n_trips += 1
            pnl = float(t.get("pnl", 0.0))
            pnl_total += pnl
            if t.get("ticker") in delisted:
                n_trips_del += 1
                pnl_del += pnl
    out["survivorship_hold40"] = {
        "n_short_trips": n_trips,
        "n_short_trips_on_delisted": n_trips_del,
        "short_pnl_total": pnl_total,
        "short_pnl_on_delisted": pnl_del,
        "delisted_pnl_fraction": (pnl_del / pnl_total) if pnl_total else None,
    }

    mn40 = cons40["market_neutral"]
    print(
        f"\n=== PEAD-short PIT [arm {args.arm} / {args.window}] hold 40 market-neutral ===\n"
        f"  net Sharpe {mn40['net_sharpe']} | PF {mn40['profit_factor']} | %pos "
        f"{mn40['pct_positive_windows']} | maxDD {mn40['max_drawdown']} | beta {mn40['beta']} "
        f"-> {'GO' if cons40['verdict'].get('go') else 'NO-GO'}",
        file=sys.stderr,
    )
    g = out.get("regime_hold40", {}).get("all_weather_gate", {})
    print(
        f"  R4 gate: spy_below_200ma net Sharpe {g.get('spy_below_200ma_net_sharpe')} "
        f"(n={g.get('spy_below_200ma_n_days')}) -> {g.get('label')}",
        file=sys.stderr,
    )
    sv = out["survivorship_hold40"]
    print(
        f"  survivorship: {sv['n_short_trips_on_delisted']}/{sv['n_short_trips']} short trips on "
        f"delisted names; delisted P&L fraction {sv['delisted_pnl_fraction']}",
        file=sys.stderr,
    )

    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as fh:
            json.dump(out, fh, indent=1, default=float)
        print(f"Wrote {args.json}", file=sys.stderr)


if __name__ == "__main__":
    main()
