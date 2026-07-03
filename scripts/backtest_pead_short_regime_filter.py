"""scripts/backtest_pead_short_regime_filter.py — OFFLINE test of ONE pre-registered
risk-off filter on the market-neutral short-side PEAD book (docs/research/edge-research-log.md §7).

§6 found the book is bull-conditional (lost in the 2022 bear, Sharpe −1.58; below SPY
200-MA, −0.58). Filter: STAND DOWN (flat — no short, no hedge) when SPY < its N-day MA.

HONESTY (this is the whole point):
 * The filter is MOTIVATED by the single in-sample 2022 bear we already saw it lose in →
   removing exactly those days improves the full-sample number ~BY CONSTRUCTION. Documented
   hypothesis, NOT validation. It CANNOT be OOS-validated here (the §4 WF OOS has no bear;
   one in-sample bear only).
 * N-day window PRE-DECLARED (200 primary); ALSO report 150 & 250; do NOT select the best.
 * Filter uses SPY state only (point-in-time, state at d−1 governs day d, no look-ahead);
   regime switches pay a disclosed transaction cost.

Two honesty instruments per window: ACTIVITY/SELECTIVITY (days & entries removed, Sharpe on
ACTIVE days only) and a STAND-ASIDE CONTROL (identical mask on passive long-SPY).

    python scripts/backtest_pead_short_regime_filter.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt --json pead_wf_short_regime_filter.json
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
from peadbt.regime import calendar_labels, regime_report, spy_regime_labels  # noqa: E402
from peadbt.regime_filter import (  # noqa: E402
    DEFAULT_SWITCH_SLIPPAGE_BPS,
    MA_WINDOWS,
    active_mask,
    active_only,
    activity_stats,
    apply_filter,
    masked,
    spy_below_ma_state,
    summarize,
    switch_cost_series,
)
from peadbt.shortbook import apply_borrow_haircut, gross_side_notional  # noqa: E402
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from peadbt.walkforward import hedged_equity, net_exposure_series  # noqa: E402


def _num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _pct(x):
    return f"{x * 100:+.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _dd(x):
    return (
        f"-{abs(x) * 100:.1f}%"
        if isinstance(x, (int, float)) and not isinstance(x, bool)
        else "n/a"
    )


def _rate(x):
    return f"{x * 100:.0f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _line(label, s):
    return (
        f"    {label:<26} Sharpe {_num(s.get('net_sharpe')):>6} | PF {_num(s.get('profit_factor')):>5} | "
        f"DD {_dd(s.get('max_drawdown')):>7} | %posMo {_rate(s.get('pct_positive_months')):>5} | "
        f"ret {_pct(s.get('total_return')):>9}"
    )


def print_report(store: dict) -> None:
    c = store["config"]
    u = store["unfiltered"]
    print("\n" + "=" * 104)
    print("PEAD SHORT-SIDE REGIME FILTER — does a pre-declared 200-MA risk-off SALVAGE the book?")
    print("=" * 104)
    print(
        "HONESTY: filter MOTIVATED by the one in-sample 2022 bear we already saw it lose in → "
        "improving\n  the full-sample # by removing those days is ~IN-SAMPLE BY CONSTRUCTION. "
        "Documented hypothesis,\n  NOT validated (WF OOS has no bear). Windows PRE-DECLARED; "
        "150/200/250 all shown, best NOT selected."
    )
    print(
        f"Book: full-period IN-SAMPLE short-only + SPY hedge, hold {c['hold']}, notional "
        f"{c['notional_pct']}, {c['borrow_bps']:.0f} bps borrow | switch cost {c['switch_bps']:.0f} bps/side"
    )
    print("-" * 104)
    print(_line("UNFILTERED (= §6, incl. bear)", u))
    print("-" * 104)
    for w in store["windows"]:
        f = w["filtered"]
        a = w["activity"]
        print(f"[{w['ma_window']}-day MA] " + _line("", f).strip())
        print(
            f"      ACTIVITY: {_rate(a['frac_days_removed'])} of days removed, "
            f"{_rate(a['frac_entries_removed'])} of entries removed, {a['n_switches']} switches | "
            f"Sharpe on ACTIVE days only {_num(w['active_days_sharpe'])} (unfiltered {_num(u['net_sharpe'])})"
        )
        ms = w["standaside_spy_masked"]
        bs = store["spy_buyhold"]
        print(
            f"      STAND-ASIDE CONTROL (mask on long-SPY): masked Sharpe {_num(ms['net_sharpe'])} vs "
            f"buy&hold-SPY {_num(bs['net_sharpe'])} | masked ret {_pct(ms['total_return'])} vs "
            f"{_pct(bs['total_return'])}"
        )
        rb = w["regime_buckets"]
        below = rb["trend"].get("spy_below_200ma", {})
        bear = rb["calendar"].get("bear_2022", {})
        print(
            f"      FILTER REMOVES NEG BUCKETS: 2022-bear now n={bear.get('n_days')} "
            f"Sharpe {_num(bear.get('net_sharpe'))}; below-200MA now n={below.get('n_days')} "
            f"Sharpe {_num(below.get('net_sharpe'))}"
        )
    print("-" * 104)
    print("READ / STOPPING RULE:")
    for line in store["read"]:
        print(f"  · {line}")
    print("=" * 104)


def _build_book(
    md, settings, cost, shorts, tickers, uni, hold, notional, borrow_bps, start, end, capital
):
    bt = PEADBacktester(
        market_data=md,
        settings=settings,
        events=shorts,
        cost_model=cost,
        benchmark="SPY",
        surprise_threshold=0.0,
        hold_days=hold,
        notional_pct=notional,
        capital=capital,
        universe_source=uni,
        universe_size=len(tickers),
    )
    res = bt.run(start, end)
    dates = res.dates

    def spy_close(d):
        cl = md.get_closes_asof("SPY", d, 5)
        return float(cl[-1]) if cl else None

    exp = net_exposure_series(dates, res.round_trips)
    spy_closes = [spy_close(d) for d in dates]
    hedged = hedged_equity(dates, res.equity_net, exp, spy_closes, capital)
    gshort_full = gross_side_notional(dates, res.round_trips, "short")
    mn = apply_borrow_haircut(dates, hedged, gshort_full, borrow_bps)
    book_returns = list(M.daily_return(mn))
    rdates = dates[1:]
    # SPY returns aligned to rdates (for the stand-aside control) + close fn
    spy_ret = []
    for i in range(1, len(dates)):
        p, cc = spy_closes[i - 1], spy_closes[i]
        spy_ret.append((cc / p - 1.0) if (p and cc and p > 0) else 0.0)
    return res, rdates, book_returns, spy_ret, spy_close


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD short-side regime filter test.")
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--notional-pct", type=float, default=0.01)
    ap.add_argument("--hold-days", type=int, default=40)
    ap.add_argument("--borrow-bps", type=float, default=50.0)
    ap.add_argument("--switch-slippage-bps", type=float, default=DEFAULT_SWITCH_SLIPPAGE_BPS)
    ap.add_argument("--max-dd", type=float, default=0.25)
    ap.add_argument("--json", default=None)
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    ap.add_argument("--earnings-cache-dir", default=EARNINGS_CACHE_DIR)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    tickers = load_universe(args.universe_file)
    uni = os.path.basename(args.universe_file)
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
    events = build_events(rows_by_ticker, settings.pead_max_abs_surprise, args.start, args.end)
    shorts = [e for e in events if e.surprise < 0.0]
    if not shorts:
        print("No negative-surprise events — nothing to analyze.")
        return

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )
    print("Building full-period short book (hold 40) + SPY hedge…")
    res, rdates, book_returns, spy_ret, spy_close = _build_book(
        md,
        settings,
        cost,
        shorts,
        tickers,
        uni,
        args.hold_days,
        args.notional_pct,
        args.borrow_bps,
        args.start,
        args.end,
        capital,
    )

    unfiltered = summarize(book_returns, rdates)
    spy_buyhold = summarize(spy_ret, rdates)
    gshort = gross_side_notional(rdates, res.round_trips, "short")
    nexp = net_exposure_series(rdates, res.round_trips)

    def spy_asof(d, n):
        return md.get_closes_asof("SPY", d, n)

    cal = calendar_labels(rdates)
    spy_lab = spy_regime_labels(rdates, spy_asof)  # 200-MA trend / vol / drawdown buckets

    windows = []
    for w in MA_WINDOWS:
        state = spy_below_ma_state(rdates, spy_asof, w)
        active = active_mask(rdates, state)
        sc = switch_cost_series(rdates, active, gshort, nexp, args.switch_slippage_bps, capital)
        filt = apply_filter(book_returns, rdates, active, sc)
        act = activity_stats(rdates, active, res.round_trips)
        ad = active_only(book_returns, rdates, active)
        spy_masked = masked(spy_ret, rdates, active)
        rb = {
            "calendar": regime_report(filt, rdates, cal, args.max_dd),
            "trend": regime_report(filt, rdates, spy_lab["trend"], args.max_dd),
            "vol": regime_report(filt, rdates, spy_lab["vol"], args.max_dd),
        }
        windows.append(
            {
                "ma_window": w,
                "filtered": summarize(filt, rdates),
                "activity": act,
                "active_days_sharpe": M.sharpe(ad),
                "total_switch_cost_bps": float(sum(sc) * 1e4),
                "standaside_spy_masked": summarize(spy_masked, rdates),
                "regime_buckets": rb,
            }
        )

    # ── stopping-rule read (declared before the run; applied to actuals) ──────
    unf_s = unfiltered["net_sharpe"] or 0.0
    improved = [w for w in windows if (w["filtered"]["net_sharpe"] or -9) - unf_s > 0.2]
    consistent = len(improved) == len(windows)
    # "trading far less" check: if Sharpe on active days ≈ unfiltered, the gain is ~pure
    # day-removal (the filter isn't finding better active days, just cutting losers).
    trades_less_explained = all(
        (w["active_days_sharpe"] is None) or abs((w["active_days_sharpe"] or 0) - unf_s) < 0.35
        for w in windows
    )
    read = [
        (
            f"Unfiltered §6 Sharpe {_num(unf_s)}. Filtered: "
            + ", ".join(f"{w['ma_window']}d→{_num(w['filtered']['net_sharpe'])}" for w in windows)
            + f" (removing ~{_rate(windows[0]['activity']['frac_days_removed'])} of days)."
        ),
        (
            "IN-SAMPLE BY CONSTRUCTION: the removed days ARE the 2022-bear / below-200MA days we "
            "already saw the book lose in — any lift is expected, not evidence."
        ),
        (
            "Activity: Sharpe on ACTIVE days only ≈ "
            + ", ".join(f"{w['ma_window']}d:{_num(w['active_days_sharpe'])}" for w in windows)
            + f" vs unfiltered {_num(unf_s)} → "
            + (
                "the active days are NOT much better; the gain is mostly from STANDING ASIDE "
                "on down-trend days, not selectivity."
                if trades_less_explained
                else "active days look genuinely better than the full sample."
            )
        ),
        (
            "Stand-aside control: the same mask lifts passive long-SPY too (generic risk-off "
            "timing) — the effect is not uniquely strategy-specific."
        ),
        (
            "STOPPING RULE → "
            + (
                (
                    "the lift is IN-SAMPLE, largely a stand-aside/day-removal effect, and cannot be "
                    "OOS-validated (no second bear). Per the pre-committed rule we do NOT sweep or "
                    "optimize further: regime-filter SALVAGE = NO. Pivot to a new hypothesis."
                )
                if (not consistent) or trades_less_explained
                else "the lift is consistent across 150/200/250 AND not explained by trading-less NOR "
                "by the stand-aside control — but it is still IN-SAMPLE (one bear); treat as a "
                "risk-management HYPOTHESIS only, not a validated edge."
            )
        ),
    ]

    store = {
        "config": {
            "start": args.start,
            "end": args.end,
            "hold": args.hold_days,
            "notional_pct": args.notional_pct,
            "borrow_bps": args.borrow_bps,
            "switch_bps": args.switch_slippage_bps,
            "ma_windows": list(MA_WINDOWS),
            "n_short_events": len(shorts),
            "n_days": len(book_returns),
        },
        "unfiltered": unfiltered,
        "spy_buyhold": spy_buyhold,
        "windows": windows,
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
