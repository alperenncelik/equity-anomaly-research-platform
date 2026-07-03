"""scripts/backtest_pead_short_regime.py — OFFLINE regime-robustness diagnostic for the
market-neutral short-side PEAD book (docs/research/edge-research-log.md §4/§5).

Question: does the hedged alpha HOLD OUTSIDE the bull, or was it just revealed by
hedging within a bull regime? 2022 has a real bear leg (S&P ~−19%, Nasdaq ~−33%) → test
IN-SAMPLE, no new data.

SCOPE (honest): the §4 walk-forward OOS begins 2022-12-21 (train 252 → the Jan–Oct 2022
bear can never be an OOS day). So this conditions the FULL-PERIOD IN-SAMPLE book —
short-only + SPY hedge, hold 40, threshold 0 (both PRE-DECLARED, nothing fitted, so
full-sample is not overfit; it is exactly what the deployable strategy trades each day).
The §4 WF GO verdict is untouched. Borrow = flat 50 bps (the §4/§5 deployable assumption).

Regime conditioning of the hedged, market-neutral daily returns:
  1. CALENDAR: 2022 (bear) vs 2023-2026 (bull)  [primary]
  2. SPY TREND: above vs below its 200-day MA (point-in-time)
  3. VOL / DRAWDOWN: high vs low trailing REALIZED-SPY-vol (proxy; no VIX feed), and
     SPY > 10% off its trailing-252 peak vs not

DIAGNOSTIC only — bars reported per bucket as a sanity check, NOT a gate; small
sub-samples, do not over-read. No fabrication.

    python scripts/backtest_pead_short_regime.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt --json pead_wf_short_regime.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics import metrics as M  # noqa: E402
from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.engine import PEADBacktester  # noqa: E402
from peadbt.events import DEFAULT_CACHE_DIR as EARNINGS_CACHE_DIR  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.regime import (  # noqa: E402
    DD_THRESHOLD,
    SPY_LOOKBACK,
    bucket_report,
    calendar_labels,
    regime_report,
    spy_regime_labels,
)
from peadbt.shortbook import (  # noqa: E402
    apply_borrow_haircut,
    gross_side_notional,
)
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from peadbt.walkforward import hedged_equity, net_exposure_series  # noqa: E402


def _bps(x):
    return f"{x * 1e4:+.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _dd(x):
    return (
        f"-{abs(x) * 100:.1f}%"
        if isinstance(x, (int, float)) and not isinstance(x, bool)
        else "n/a"
    )


def _rate(x):
    return f"{x * 100:.0f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _bucket_line(label, b):
    go = b.get("verdict")
    v = ("GO" if go and go.get("go") else "no") if go else "—"
    return (
        f"    {label:<18} n={b.get('n_days'):>4}d | mean {_bps(b.get('mean_daily')):>8} bps/d | "
        f"Sharpe {_num(b.get('net_sharpe')):>6} | PF {_num(b.get('profit_factor')):>5} | "
        f"DD {_dd(b.get('max_drawdown')):>7} | %posMo {_rate(b.get('pct_positive_months')):>5} | {v}"
    )


def print_report(store: dict) -> None:
    c = store["config"]
    print("\n" + "=" * 104)
    print(
        "PEAD SHORT-SIDE REGIME ROBUSTNESS — does the market-neutral alpha hold outside the bull?"
    )
    print("=" * 104)
    print(
        "DIAGNOSTIC (not a gate). Bars per bucket = sanity check only; small samples → do not over-read."
    )
    print(
        f"Full-period IN-SAMPLE book: short-only + SPY hedge, hold {c['hold']}, notional {c['notional_pct']}, "
        f"{c['borrow_bps']:.0f} bps borrow | {c['n_short_events']} short events, {c['n_days']} days"
    )
    print(
        f"Overall (all days): Sharpe {_num(store['overall']['net_sharpe'])} | "
        f"mean {_bps(store['overall']['mean_daily'])} bps/d | PF {_num(store['overall']['profit_factor'])} | "
        f"maxDD {_dd(store['overall']['max_drawdown'])}"
    )

    fam = store["families"]
    print("-" * 104)
    print("[1] CALENDAR (primary) — does it stay positive through the 2022 bear?")
    for lab in ("bear_2022", "bull_2023on"):
        if lab in fam["calendar"]:
            print(_bucket_line(lab, fam["calendar"][lab]))
    print("-" * 104)
    print("[2] SPY TREND — above vs below the 200-day MA (point-in-time):")
    for lab in ("spy_above_200ma", "spy_below_200ma", "unknown"):
        if lab in fam["trend"]:
            print(_bucket_line(lab, fam["trend"][lab]))
    print("-" * 104)
    print(
        f"[3a] REALIZED-VOL proxy (NO VIX feed — trailing {c['vol_window']}d SPY vol, median split "
        f"@ {_rate(store['vol_median'])} ann):"
    )
    for lab in ("high_vol", "low_vol", "unknown"):
        if lab in fam["vol"]:
            print(_bucket_line(lab, fam["vol"][lab]))
    print(f"[3b] SPY DRAWDOWN (> {DD_THRESHOLD * 100:.0f}% off trailing-252 peak) vs normal:")
    for lab in ("spy_drawdown", "spy_normal", "unknown"):
        if lab in fam["drawdown"]:
            print(_bucket_line(lab, fam["drawdown"][lab]))

    print("-" * 104)
    print("HONEST READ:")
    for line in store["read"]:
        print(f"  · {line}")
    print("=" * 104)


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD short-side regime robustness.")
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--notional-pct", type=float, default=0.01)
    ap.add_argument("--hold-days", type=int, default=40)
    ap.add_argument("--borrow-bps", type=float, default=50.0)
    ap.add_argument("--max-dd", type=float, default=0.25)
    ap.add_argument("--json", default=None)
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    ap.add_argument("--earnings-cache-dir", default=EARNINGS_CACHE_DIR)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    tickers = load_universe(args.universe_file)
    max_abs = settings.pead_max_abs_surprise
    capital = float(settings.backtest_initial_capital)

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set — cannot fetch earnings. Nothing fabricated.")
        return
    print(f"Fetching earnings: {len(tickers)} tickers, {args.start}→{args.end}…")
    rows_by_ticker, _ = fetch_earnings(
        client,
        tickers,
        args.start,
        args.end,
        cache_dir=args.earnings_cache_dir,
        use_cache=not args.no_cache,
    )
    events = build_events(rows_by_ticker, max_abs, args.start, args.end)
    shorts = [e for e in events if e.surprise < 0.0]
    if not shorts:
        print("No negative-surprise events — nothing to analyze.")
        return
    print(f"Short (negative-surprise) events: {len(shorts)}")

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    # Full-period IN-SAMPLE short book (fixed pre-declared params → not overfit).
    print("Running full-period short book (hold 40) + SPY hedge…")
    bt = PEADBacktester(
        market_data=md,
        settings=settings,
        events=shorts,
        cost_model=cost,
        benchmark="SPY",
        surprise_threshold=0.0,
        hold_days=args.hold_days,
        notional_pct=args.notional_pct,
        capital=capital,
        universe_source=os.path.basename(args.universe_file),
        universe_size=len(tickers),
    )
    res = bt.run(args.start, args.end)
    dates = res.dates

    def spy_close(d):
        cl = md.get_closes_asof("SPY", d, 5)
        return float(cl[-1]) if cl else None

    exp = net_exposure_series(dates, res.round_trips)  # net short (≤0)
    spy_closes = [spy_close(d) for d in dates]
    hedged = hedged_equity(dates, res.equity_net, exp, spy_closes, capital)  # + long SPY
    gshort = gross_side_notional(dates, res.round_trips, "short")
    mn = apply_borrow_haircut(dates, hedged, gshort, args.borrow_bps)  # net borrow

    returns = list(M.daily_return(mn))
    rdates = dates[1:]  # each return's date (len matches)

    # ── regime labels ─────────────────────────────────────────────────────────
    cal = calendar_labels(rdates)
    spy = spy_regime_labels(
        rdates, lambda d, n: md.get_closes_asof("SPY", d, n), lookback=SPY_LOOKBACK
    )

    overall = bucket_report(returns, rdates, args.max_dd)
    families = {
        "calendar": regime_report(returns, rdates, cal, args.max_dd),
        "trend": regime_report(returns, rdates, spy["trend"], args.max_dd),
        "vol": regime_report(returns, rdates, spy["vol"], args.max_dd),
        "drawdown": regime_report(returns, rdates, spy["drawdown"], args.max_dd),
    }

    # ── honest read ───────────────────────────────────────────────────────────
    def pos(fam, lab):
        b = families[fam].get(lab, {})
        m, s = b.get("mean_daily"), b.get("net_sharpe")
        return (m is not None and m > 0), m, s

    bear_ok, bear_m, bear_s = pos("calendar", "bear_2022")
    below_ok, below_m, below_s = pos("trend", "spy_below_200ma")
    hv_ok, hv_m, hv_s = pos("vol", "high_vol")
    dd_ok, dd_m, dd_s = pos("drawdown", "spy_drawdown")
    all_stress_pos = bear_ok and below_ok and hv_ok and dd_ok
    read = [
        (
            f"2022 BEAR leg: mean {_bps(bear_m)} bps/d (Sharpe {_num(bear_s)}) — "
            f"{'POSITIVE' if bear_ok else 'NOT positive'} through the bear."
        ),
        (
            f"SPY BELOW 200-MA: mean {_bps(below_m)} bps/d (Sharpe {_num(below_s)}) — "
            f"{'positive' if below_ok else 'negative'} when the trend is down."
        ),
        (
            f"HIGH-VOL months: mean {_bps(hv_m)} bps/d (Sharpe {_num(hv_s)}); "
            f"SPY-DRAWDOWN days: mean {_bps(dd_m)} bps/d (Sharpe {_num(dd_s)})."
        ),
        (
            "READ: "
            + (
                "all bear/stress buckets POSITIVE → strong evidence of regime-AGNOSTIC "
                "idiosyncratic alpha (not just bull-revealed)."
                if all_stress_pos
                else "the edge is NOT uniformly positive across stress buckets → flag; it may lean "
                "on calmer/bull conditions. Read the buckets above."
            )
        ),
        "Full-period IN-SAMPLE (fixed pre-declared params, not overfit); the §4 WF OOS starts "
        "2022-12-21 so it structurally cannot cover the 2022 bear. Sub-samples are small — "
        "diagnostic, not a re-verdict. Vol is a REALIZED proxy (no VIX feed).",
    ]

    store = {
        "config": {
            "start": args.start,
            "end": args.end,
            "hold": args.hold_days,
            "notional_pct": args.notional_pct,
            "borrow_bps": args.borrow_bps,
            "n_short_events": len(shorts),
            "n_days": len(returns),
            "vol_window": 21,
            "book": "full-period IN-SAMPLE short-only + SPY hedge (not the WF OOS — "
            "OOS starts 2022-12-21 and cannot cover the 2022 bear)",
        },
        "overall": overall,
        "vol_median": spy["vol_median"],
        "families": families,
        "read": read,
    }
    print_report(store)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(store, f, indent=2)
        print(f"Wrote JSON {args.json}")
    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(f"Price cache: {st['hits']} hits, {st['misses']} misses, {st['files']} files")


if __name__ == "__main__":
    main()
