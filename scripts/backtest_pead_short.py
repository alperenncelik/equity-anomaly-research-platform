"""scripts/backtest_pead_short.py — OFFLINE, dev-only SHORT-SIDE PEAD walk-forward.

Job-3/4 verdict: the PEAD LONG book is bull beta (hedged NO-GO); the only genuine
idiosyncratic drift is on the SHORT side. This script tests whether that short drift
is a DEPLOYABLE MARKET-NEUTRAL edge, on the SAME validated configuration (455 names,
diversified --notional-pct 0.01, walk-forward train 252 / test 126 / step 126).

PRE-REGISTERED thresholds (fixed before the run — printed up front, not moved):
  net Sharpe > 0.3, profit factor > 1.05, %positive windows > 60, max DD ≤ 25%,
  AND the edge must survive NET OF MARKET — the beta-1 SPY-hedged / market-neutral
  numbers are the headline.

Two constructions (existing long-book behavior untouched; see peadbt/shortbook.py):
  1. short-only negative-surprise names + SPY hedge (isolate the short alpha);
  2. dollar-neutral long/short (longs DRAG — reported, not hidden).
Both net of a DISCLOSED short-financing haircut (flat annualized bps on short notional).
Short drift is strongest at hold 40/60 → hold 40 primary, hold 60 also reported.

Reuses the existing PEADWalkForward with a SINGLE fixed combo (no grid search); the
short/long sub-books it already computes drive the constructions. NOT run by the
scheduler. Needs EODHD_API_KEY (earnings) + POLYGON_API_KEY (prices).

    python scripts/backtest_pead_short.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt --notional-pct 0.01 \
        --json pead_wf_short.json --out pead_wf_short.png
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.events import DEFAULT_CACHE_DIR as EARNINGS_CACHE_DIR  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.shortbook import DEFAULT_BORROW_BPS, build_constructions  # noqa: E402
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from peadbt.walkforward import PEADWalkForward  # noqa: E402


def _fmt_pct(x):
    return f"{x * 100:+.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _fmt_num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _fmt_dd(x):
    return (
        f"-{abs(x) * 100:.2f}%"
        if isinstance(x, (int, float)) and not isinstance(x, bool)
        else "n/a"
    )


def _fmt_rate(x):
    return f"{x * 100:.1f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _go(v):
    return "GO ✅" if v.get("go") else "NO-GO ❌"


def _line(label, s):
    return (
        f"    {label:<28} Sharpe {_fmt_num(s.get('net_sharpe')):>6} | "
        f"ret {_fmt_pct(s.get('net_return')):>9} | PF {_fmt_num(s.get('profit_factor')):>5} | "
        f"DD {_fmt_dd(s.get('max_drawdown')):>8} | %pos {_fmt_rate((s.get('pct_positive_windows') or 0)/100):>6} | "
        f"beta {_fmt_num(s.get('beta')):>6}"
    )


def print_report(store: dict) -> None:
    print("\n" + "=" * 100)
    print("PEAD SHORT-SIDE WALK-FORWARD — is the short drift a market-neutral edge?")
    print("=" * 100)
    print(
        "PRE-REGISTERED thresholds (fixed before the run): net Sharpe > 0.3 | PF > 1.05 | "
        "%pos > 60 | maxDD ≤ 25%"
    )
    print(
        "   AND must survive net of market → the SPY-hedged / market-neutral row is the headline."
    )
    print(
        f"   Short-financing haircut assumed: {store['borrow_bps']:.0f} bps/yr on short notional "
        "(conservative for liquid large-caps; hard-to-borrow >> this)."
    )

    for hold, cons in store["by_hold"].items():
        so = cons["short_only"]
        dn = cons["dollar_neutral"]
        print("-" * 100)
        print(f"HOLD {hold} TRADING DAYS")
        print(
            f"  [1] SHORT-ONLY (+SPY hedge) — {so['n_short_trades']} short trades, {so['n_windows']} windows:"
        )
        print(_line("gross (market-exposed)", so["gross_of_borrow_market_exposed"]))
        print(_line("net of borrow (mkt-exp)", so["net_of_borrow_market_exposed"]))
        print(_line("MARKET-NEUTRAL (headline)", so["market_neutral"]))
        print(f"      → VERDICT: {_go(so['verdict'])}")
        print(
            f"  [2] DOLLAR-NEUTRAL long/short — {dn['n_long_trades']} long / {dn['n_short_trades']} short:"
        )
        print(_line("gross of borrow", dn["gross_of_borrow"]))
        print(_line("net of borrow (headline)", dn["net_of_borrow"]))
        print(
            f"      → VERDICT: {_go(dn['verdict'])}  (longs have negative market-adj drift → they DRAG)"
        )

    print("-" * 100)
    print("CAVEATS (honest):")
    for c in (
        "SHORTS AREN'T FREE: borrow modeled as a flat rate; real borrow varies by name/date and "
        "spikes for hard-to-borrow — capacity risk NOT captured. Gross vs net shown for sensitivity.",
        "SMALL SHORT SAMPLE (~1.5k negative-surprise events over 4.5y) → wider error bars than the long side.",
        "Single bull regime (2022-2026); EPS-surprise only; survivorship (current 455-name list).",
        "PF is DAILY-P&L based (the hedge/dollar-neutral overlays are not discrete round-trips); "
        "the long-book WF verdict logic is untouched.",
    ):
        print(f"  · {c}")
    print("=" * 100)


def render_chart(store: dict, out_path: str) -> None:
    """Headline market-neutral short-only equity (primary hold) — gross vs net borrow."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    hold = store["primary_hold"]
    so = store["by_hold"][hold]["short_only"]
    eq = so.get("_headline_equity") or []
    if len(eq) < 2:
        print("Not enough headline points to chart (need >= 2). Nothing fabricated.")
        return
    x = list(range(len(eq)))
    peak = eq[0]
    dd = []
    for v in eq:
        peak = max(peak, v)
        dd.append((v / peak - 1.0) * 100 if peak else 0.0)
    fig, (ax_eq, ax_dd) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    ax_eq.plot(
        x, eq, color="#6a51a3", linewidth=1.5, label="short-only market-neutral (net borrow)"
    )
    ax_eq.set_ylabel("Equity ($)")
    s = so["market_neutral"]
    go_plain = "GO" if so["verdict"].get("go") else "NO-GO"
    ax_eq.set_title(
        f"PEAD short-side (hold {hold}) market-neutral [{go_plain}] — "
        f"net {_fmt_pct(s.get('net_return'))} · Sharpe {_fmt_num(s.get('net_sharpe'))} · "
        f"maxDD {_fmt_dd(s.get('max_drawdown'))} · beta {_fmt_num(s.get('beta'))}"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)
    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("OOS calendar day (folds stitched)")
    ax_dd.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def _json_safe(cons: dict) -> dict:
    """Drop the private in-memory equity curves from the JSON payload."""
    out = {"borrow_bps": cons["borrow_bps"]}
    for name in ("short_only", "dollar_neutral"):
        out[name] = {k: v for k, v in cons[name].items() if not k.startswith("_")}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE short-side PEAD walk-forward (dev-only).")
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument(
        "--notional-pct", type=float, default=0.01, help="notional per event (× capital)"
    )
    ap.add_argument("--hold-days", type=int, default=40, help="primary hold (trading days)")
    ap.add_argument("--also-hold", type=int, default=60, help="second hold to report")
    ap.add_argument("--surprise-threshold", type=float, default=0.0, help="min |EPS surprise|")
    ap.add_argument(
        "--short-borrow-bps",
        type=float,
        default=DEFAULT_BORROW_BPS,
        help="annualized borrow bps on short notional (disclosed assumption)",
    )
    ap.add_argument("--max-dd", type=float, default=0.25, help="max-drawdown bound for the verdict")
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--json", default=None)
    ap.add_argument("--out", default="pead_wf_short.png")
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    ap.add_argument("--earnings-cache-dir", default=EARNINGS_CACHE_DIR)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    tickers = load_universe(args.universe_file)
    max_abs = settings.pead_max_abs_surprise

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
        print("No gated events — nothing to analyze (missing = reported, not guessed).")
        return

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )
    capital = float(settings.backtest_initial_capital)

    holds = [args.hold_days] + ([args.also_hold] if args.also_hold != args.hold_days else [])
    store = {"borrow_bps": args.short_borrow_bps, "primary_hold": args.hold_days, "by_hold": {}}
    for hold in holds:
        print(f"Walk-forward (fixed hold {hold}, threshold {args.surprise_threshold})…")
        wf = PEADWalkForward(
            events=events,
            settings=settings,
            cost_model=cost,
            market_data=md,
            benchmark=args.benchmark,
            grid=[{"hold_days": hold, "surprise_threshold": args.surprise_threshold}],
            notional_pct=args.notional_pct,
            universe_source=os.path.basename(args.universe_file),
            universe_size=len(tickers),
        )
        res = wf.run(
            args.start, args.end, train_days=252, test_days=126, step_days=126, max_dd=args.max_dd
        )
        cons = build_constructions(
            res, wf._spy_close, wf._spy_returns, capital, args.short_borrow_bps, args.max_dd
        )
        store["by_hold"][hold] = cons

    print_report(store)
    render_chart(store, args.out)
    if args.json:
        payload = {
            "config": {
                "start": args.start,
                "end": args.end,
                "notional_pct": args.notional_pct,
                "holds": holds,
                "borrow_bps": args.short_borrow_bps,
                "max_dd": args.max_dd,
                "surprise_threshold": args.surprise_threshold,
                "universe_size": len(tickers),
            },
            "by_hold": {str(h): _json_safe(c) for h, c in store["by_hold"].items()},
        }
        with open(args.json, "w") as f:
            json.dump(payload, f, indent=2)
        print(f"Wrote JSON {args.json}")

    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(f"Price cache: {st['hits']} hits, {st['misses']} misses, {st['files']} files")


if __name__ == "__main__":
    main()
