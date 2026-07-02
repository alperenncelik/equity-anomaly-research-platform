"""scripts/pead_market_adjusted.py — OFFLINE, dev-only MARKET-ADJUSTED diagnostics
for the event-driven PEAD book. Is the PEAD long edge real idiosyncratic
post-earnings drift, or just bull-market beta (2022-2026 bull regime)?

DIAGNOSTIC ONLY — no pre-registered thresholds, no gate, does NOT touch the
walk-forward verdict. Reuses peadbt.events + the on-disk-cached price provider; the
live pipeline is untouched. Never run by the scheduler.

Two diagnostics (see peadbt/market_adjusted.py):
  1. down-market split — book daily returns conditioned on SPY sign (days + months);
  2. per-event CAR — stock return − SPY return over each hold window, signed by the
     surprise direction, averaged by direction × hold (+ a trailing-beta variant).

Run from the repo root (needs EODHD_API_KEY for earnings + POLYGON_API_KEY for
prices in the env / .env):

    python scripts/pead_market_adjusted.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt
    python scripts/pead_market_adjusted.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt --json pead_market_adjusted.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.engine import business_days  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.events import DEFAULT_CACHE_DIR as EARNINGS_CACHE_DIR  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.market_adjusted import (  # noqa: E402
    DEFAULT_BETA_WINDOW,
    DEFAULT_BOOK_HOLD,
    DEFAULT_HOLDS,
    MarketAdjustedAnalysis,
)
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402


def _bps(x):
    return (
        f"{x * 1e4:+.2f} bps" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"
    )


def _pct(x):
    return f"{x * 100:+.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _rate(x):
    return f"{x * 100:.1f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _row_daily(label: str, s: dict) -> str:
    return (
        f"  {label:<16} n={s.get('n'):>5} | mean {_bps(s.get('mean')):>13} | "
        f"ann {_pct(s.get('ann_return')):>9} | Sharpe {_num(s.get('sharpe')):>6} | "
        f"hit {_rate(s.get('hit_rate')):>6}"
    )


def print_report(res: dict) -> None:
    m = res["meta"]
    print("\n" + "=" * 88)
    print("PEAD MARKET-ADJUSTED DIAGNOSTICS — is the edge idiosyncratic drift or bull beta?")
    print("=" * 88)
    print(
        f"Universe events: {m['n_events']} | {m['start']}→{m['end']} | benchmark {m['benchmark']} | "
        f"threshold {m['surprise_threshold']}"
    )
    print(
        f"Book (equal-weight == diversified sizing) hold={m['book_hold']}d | "
        f"CAR holds={m['car_holds']} | beta window={m['beta_window']}d"
    )

    # ── Diagnostic 1: down-market split ──────────────────────────────────────
    dm = res["down_market"]
    daily = dm["daily"]
    print("-" * 88)
    print("1) DOWN-MARKET SPLIT — book daily return conditioned on SPY sign")
    print(f"   (book = mean daily return of live positions on {m['book_days']} days with exposure)")
    print(_row_daily("ALL days", daily["all"]))
    print(_row_daily("SPY-UP days", daily["spy_up_days"]))
    print(_row_daily("SPY-DOWN days", daily["spy_down_days"]))
    mo = dm["monthly"]
    neg, pos = mo["spy_negative_months"], mo["spy_positive_months"]
    print(f"   Months ({mo['n_months']} total):")
    print(
        f"     SPY-negative months: n={neg.get('n')} | mean book {_pct(neg.get('mean'))} | "
        f"hit {_rate(neg.get('hit_rate'))}"
    )
    print(
        f"     SPY-positive months: n={pos.get('n')} | mean book {_pct(pos.get('mean'))} | "
        f"hit {_rate(pos.get('hit_rate'))}"
    )
    down_mean = daily["spy_down_days"].get("mean")
    if isinstance(down_mean, (int, float)):
        verdict = (
            "POSITIVE on SPY-down days → not pure beta"
            if down_mean > 0
            else "NEGATIVE on SPY-down days → beta-like"
        )
        print(f"   → book on SPY-down days: {_bps(down_mean)} ({verdict})")

    # ── Diagnostic 2: per-event CAR ──────────────────────────────────────────
    car = res["car"]
    print("-" * 88)
    print("2) PER-EVENT CAR — signed drift = dir·(stock ret − SPY ret) over the hold window")
    if not m.get("compute_beta"):
        print("   (beta-adj column skipped via --no-beta-adj; market-adj beta=1 shown)")
    print(
        f"   {'hold':>5} {'dir':>6} {'n':>6} {'raw':>10} {'mkt-adj':>10} {'t':>7} "
        f"{'%pos':>7} {'beta-adj':>10}"
    )
    for h in car["holds"]:
        blk = car["by_hold"][h]
        for side in ("long", "short", "all"):
            g = blk[side]
            raw = g["raw"]["mean"]
            ma = g["market_adj"]
            ba = g["beta_adj"]["mean"]
            print(
                f"   {h:>5} {side:>6} {g['n_events']:>6} {_pct(raw):>10} {_pct(ma['mean']):>10} "
                f"{_num(ma['t_stat']):>7} {_rate(ma['pct_pos']):>7} {_pct(ba):>10}"
            )
        print()

    print("-" * 88)
    print("CAVEATS (diagnostic, not a gate):")
    for c in (
        "Single regime: 2022-2026 was a bull market; this splits WITHIN it (down days/"
        "months exist) but cannot substitute for a full bear regime.",
        "Book is EQUAL-WEIGHT of live positions (== diversified --notional-pct in return "
        "space, scale-invariant); direction = sign(EPS surprise) with the stated threshold.",
        "EPS-surprise only; survivorship bias (current 455-name list); a market holiday "
        "reuses the prior close (daily return 0), matching the engine.",
        "market-adj uses beta=1 (return − SPY); beta-adj uses a per-event trailing-beta "
        "estimate (None when < window obs → excluded, not guessed).",
    ):
        print(f"  · {c}")
    print("=" * 88)


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD market-adjusted diagnostics (dev-only).")
    ap.add_argument("--start", default="2022-01-01", help="range start YYYY-MM-DD")
    ap.add_argument("--end", default="2026-06-30", help="range end YYYY-MM-DD")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE, help="ticker list")
    ap.add_argument("--benchmark", default="SPY", help="market proxy ticker")
    ap.add_argument(
        "--book-hold", type=int, default=DEFAULT_BOOK_HOLD, help="hold for the daily book"
    )
    ap.add_argument(
        "--holds",
        default=",".join(str(h) for h in DEFAULT_HOLDS),
        help="comma-separated hold horizons for the CAR table",
    )
    ap.add_argument(
        "--beta-window", type=int, default=DEFAULT_BETA_WINDOW, help="trailing beta window"
    )
    ap.add_argument(
        "--no-beta-adj",
        action="store_true",
        help="skip the trailing-beta-adjusted CAR variant (avoids the lookback-"
        f"{DEFAULT_BETA_WINDOW} fetch storm; market-adj beta=1 still computed)",
    )
    ap.add_argument(
        "--surprise-threshold", type=float, default=0.0, help="min |EPS surprise| to include"
    )
    ap.add_argument("--json", default=None, help="optional JSON output path")
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR, help="on-disk PRICE cache dir")
    ap.add_argument(
        "--earnings-cache-dir", default=EARNINGS_CACHE_DIR, help="on-disk EARNINGS cache dir"
    )
    ap.add_argument("--no-cache", action="store_true", help="bypass both on-disk caches")
    args = ap.parse_args()

    settings = get_settings()
    tickers = load_universe(args.universe_file)
    max_abs = settings.pead_max_abs_surprise
    holds = tuple(int(h) for h in args.holds.split(",") if h.strip())

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set — cannot fetch earnings. Nothing fabricated.")
        return
    print(f"Fetching earnings: {len(tickers)} tickers, {args.start}→{args.end}…")
    rows_by_ticker, fstats = fetch_earnings(
        client,
        tickers,
        args.start,
        args.end,
        cache_dir=args.earnings_cache_dir,
        use_cache=not args.no_cache,
    )
    events = build_events(rows_by_ticker, max_abs, args.start, args.end)
    print(
        f"Earnings: {fstats['misses']} network, {fstats['hits']} cached | {len(events)} gated events"
    )
    if not events:
        print("No gated events in range — nothing to analyze (missing = reported, not guessed).")
        return

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )
    dates = business_days(args.start, args.end)
    print("Computing market-adjusted diagnostics (first run fetches prices, cached thereafter)…")
    analysis = MarketAdjustedAnalysis(
        market_data=md,
        events=events,
        dates=dates,
        benchmark=args.benchmark,
        book_hold=args.book_hold,
        car_holds=holds,
        beta_window=args.beta_window,
        surprise_threshold=args.surprise_threshold,
        compute_beta=not args.no_beta_adj,
    )
    res = analysis.run()

    print_report(res)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res, f, indent=2)
        print(f"Wrote JSON {args.json}")

    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(f"Price cache: {st['hits']} hits, {st['misses']} misses, {st['files']} files")


if __name__ == "__main__":
    main()
