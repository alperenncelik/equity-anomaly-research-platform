"""scripts/backtest_pead_wf.py — OFFLINE, dev-only PRE-REGISTERED WALK-FORWARD
validation of the event-driven PEAD backtest. The honest OOS test of whether the
EPS-surprise drift edge is real or an in-sample / bull-market mirage.

Rolls train/test folds over [start, end] (assignment by EVENT ENTRY DATE), sweeps a
tiny grid on each IS window, picks the IS-best combo by a stated objective (default:
IS net Sharpe), evaluates ONLY that combo out-of-sample, stitches the per-fold OOS
trade P&L into one OOS curve, and checks it against thresholds fixed BEFORE the run.
Reports LONG-vs-SHORT-vs-COMBINED, OOS beta/exposure, per-fold IS↔OOS gap + parameter
stability, and positive-window stats — to judge the long-bias concern honestly.

Like the other scripts/ tools this is NOT live trading and is never run by the
scheduler. Earnings via EODHD + prices via Polygon, both on-disk cached.

Run from the repo root (needs EODHD_API_KEY + POLYGON_API_KEY in the env / .env):

    python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30
    python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 \
        --train-days 252 --test-days 126 --step-days 126 --max-dd 0.25 \
        --out pead_wf.png --json pead_wf.json

NOTE: 126d test windows keep ~60 events/window (events are sparse across ~30 names);
smaller windows give more folds but noisier per-window stats — a deliberate trade-off.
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
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from peadbt.walkforward import OBJECTIVES, PEADWalkForward  # noqa: E402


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


def _fmt_params(p: dict) -> str:
    return f"h{p.get('hold_days')}/t{p.get('surprise_threshold')}"


def print_report(res, objective: str) -> None:
    print("\n" + "=" * 96)
    print(
        f"PEAD WALK-FORWARD — objective: {objective} (IS picks, OOS judges) — "
        f"train {res.train_days}d / test {res.test_days}d / step {res.step_days}d"
    )
    print("=" * 96)

    # Per-fold table: the IS→OOS Sharpe gap is the overfitting signal.
    print(
        f"{'fold':>4} {'IS window':>23} {'OOS window':>23} {'best(h/t)':>12} "
        f"{'nOOS':>5} {'IS':>7} {'OOSs':>7} {'gap':>7} {'OOSret':>9}"
    )
    print("-" * 96)
    for fr in res.folds:
        f = fr.fold
        isw = f"{f['is_start']}→{f['is_end']}"
        oosw = f"{f['oos_start']}→{f['oos_end']}"
        is_s = fr.is_metric
        oos_s = fr.oos.get("net_sharpe")
        gap = (
            (is_s - oos_s)
            if isinstance(is_s, (int, float)) and isinstance(oos_s, (int, float))
            else None
        )
        print(
            f"{f['index']:>4} {isw:>23} {oosw:>23} {_fmt_params(fr.best_params):>12} "
            f"{fr.n_oos_events:>5} {_fmt_num(is_s):>7} {_fmt_num(oos_s):>7} {_fmt_num(gap):>7} "
            f"{_fmt_pct(fr.oos.get('net_return')):>9}"
        )
    for sk in res.skipped:
        print(f"  · SKIPPED fold {sk.get('index', '?')}: {sk.get('reason')}")
    print("-" * 96)

    s = res.stitched_summary or {}
    if not s:
        print("No completed folds — nothing to stitch (nothing fabricated).")
        print("=" * 96)
        return

    print("STITCHED OUT-OF-SAMPLE (the verdict basis):")
    print(
        f"OOS windows: {s.get('n_windows')} | OOS days: {s.get('n_oos_days')} | "
        f"Round-trips: {s.get('n_round_trips')} | Final net: ${(s.get('final_equity_net') or 0):,.0f}"
    )
    print(
        f"Sharpe  — gross {_fmt_num(s.get('gross_sharpe'))} | net {_fmt_num(s.get('net_sharpe'))} "
        f"| Sortino {_fmt_num(s.get('sortino'))}"
    )
    print(
        f"Return  — gross {_fmt_pct(s.get('gross_return'))} | net {_fmt_pct(s.get('net_return'))}"
    )
    print(
        f"Profit factor {_fmt_num(s.get('profit_factor'))} | Hit rate {_fmt_rate(s.get('hit_rate'))} "
        f"| Max DD (net) {_fmt_dd(s.get('max_drawdown'))}"
    )
    print(
        f"Turnover annualized {_fmt_num(s.get('annualized_turnover'))}x | "
        f"Avg exposure — net {_fmt_rate(s.get('avg_net_exposure_pct'))} / "
        f"gross {_fmt_rate(s.get('avg_gross_exposure_pct'))}"
    )
    print(
        f"vs {s.get('benchmark_symbol')}: beta {_fmt_num(s.get('beta'))} | "
        f"alpha {_fmt_pct(s.get('alpha'))} | IR {_fmt_num(s.get('information_ratio'))}"
    )

    # long-bias diagnostic — is all the edge from longs in a bull run?
    dec = res.decomposition or {}
    print("-" * 96)
    print("LONG / SHORT / COMBINED (OOS) — is the edge one-sided?")
    for name in ("long_only", "short_only", "combined"):
        b = dec.get(name) or {}
        print(
            f"  {name:<11} Sharpe {_fmt_num(b.get('net_sharpe')):>6} | "
            f"PF {_fmt_num(b.get('profit_factor')):>6} | trades {b.get('n_trades')} | "
            f"net {_fmt_pct(b.get('net_return')) if 'net_return' in b else 'n/a'}"
        )

    d = res.distribution or {}
    w = d.get("worst_window") or {}
    print("-" * 96)
    print(
        f"Distribution: {d.get('n_positive_windows')}/{d.get('n_windows')} OOS windows positive "
        f"({_fmt_rate((d.get('pct_positive_windows') or 0) / 100)})"
    )
    print(
        f"Worst OOS window: fold {w.get('fold')} {w.get('oos_start')}→{w.get('oos_end')} "
        f"[{_fmt_params(w.get('params') or {})}] net {_fmt_pct(w.get('net_return'))} "
        f"(Sharpe {_fmt_num(w.get('net_sharpe'))}, DD {_fmt_dd(w.get('max_drawdown'))})"
    )
    print(f"Parameter stability (level → # folds chosen): {res.param_stability}")

    _print_verdict(res.verdict, res.max_dd_bound)
    _print_market_split(res)
    _print_hedge(res)
    print("=" * 96)


def _fmt_bps(x):
    return (
        f"{x * 1e4:+.2f} bps" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"
    )


def _print_market_split(res) -> None:
    ms = getattr(res, "market_split", None) or {}
    daily = ms.get("daily") or {}
    if not daily:
        return
    up, down = daily.get("spy_up_days") or {}, daily.get("spy_down_days") or {}
    mo = ms.get("monthly") or {}
    neg, pos = mo.get("spy_negative_months") or {}, mo.get("spy_positive_months") or {}
    s = res.stitched_summary or {}
    print("-" * 96)
    print("MARKET EXPOSURE OF THE VALIDATED BOOK (Task 1 — is beta ≈ 0 real or an artifact?):")
    print(
        f"  beta vs SPY: aligned {_fmt_num(ms.get('beta'))} | "
        f"benchmark_comparison {_fmt_num(s.get('beta'))}"
    )
    print(
        f"  SPY-UP days   n={up.get('n')}: mean {_fmt_bps(up.get('mean'))} | "
        f"Sharpe {_fmt_num(up.get('sharpe'))} | hit {_fmt_rate(up.get('hit_rate'))}"
    )
    print(
        f"  SPY-DOWN days n={down.get('n')}: mean {_fmt_bps(down.get('mean'))} | "
        f"Sharpe {_fmt_num(down.get('sharpe'))} | hit {_fmt_rate(down.get('hit_rate'))}"
    )
    print(
        f"  Months: SPY-neg n={neg.get('n')} mean book {_fmt_pct(neg.get('mean'))} "
        f"hit {_fmt_rate(neg.get('hit_rate'))} | SPY-pos n={pos.get('n')} "
        f"mean {_fmt_pct(pos.get('mean'))} hit {_fmt_rate(pos.get('hit_rate'))}"
    )


def _print_hedge(res) -> None:
    h = getattr(res, "hedged_summary", None) or {}
    if not h:
        return
    s = res.stitched_summary or {}
    uv, hv = res.verdict or {}, res.hedged_verdict or {}
    print("-" * 96)
    print("UNHEDGED vs SPY-HEDGED (Task 2 — does the GO survive net of market?):")
    print(f"  {'metric':<20}{'unhedged':>16}{'hedged (β1 SPY)':>18}")
    print(
        f"  {'net Sharpe':<20}{_fmt_num(s.get('net_sharpe')):>16}{_fmt_num(h.get('net_sharpe')):>18}"
    )
    print(
        f"  {'net return':<20}{_fmt_pct(s.get('net_return')):>16}{_fmt_pct(h.get('net_return')):>18}"
    )
    print(
        f"  {'profit factor':<20}{_fmt_num(s.get('profit_factor')) + ' (trade)':>16}"
        f"{_fmt_num(h.get('profit_factor')) + ' (daily)':>18}"
    )
    print(
        f"  {'  unhedged daily PF':<20}{_fmt_num(h.get('unhedged_daily_profit_factor')):>16}{'—':>18}"
    )
    print(
        f"  {'%positive windows':<20}{_fmt_rate((s.get('pct_positive_windows') or 0) / 100):>16}"
        f"{_fmt_rate((h.get('pct_positive_windows') or 0) / 100):>18}"
    )
    print(
        f"  {'max drawdown':<20}{_fmt_dd(s.get('max_drawdown')):>16}{_fmt_dd(h.get('max_drawdown')):>18}"
    )
    print(f"  {'beta vs SPY':<20}{_fmt_num(s.get('beta')):>16}{_fmt_num(h.get('beta')):>18}")
    print(
        f"  {'VERDICT':<20}{('GO ✅' if uv.get('go') else 'NO-GO ❌'):>16}"
        f"{('GO ✅' if hv.get('go') else 'NO-GO ❌'):>18}"
    )
    print("  (unhedged verdict PF is trade-based & unchanged; hedged PF is daily-P&L, since")
    print("   the SPY overlay is not a discrete round-trip. net Sharpe is the headline.)")


def _print_verdict(verdict: dict, max_dd_bound: float) -> None:
    print("-" * 96)
    print("PRE-REGISTERED VERDICT (thresholds fixed before the run — no goalpost moving):")
    for c in verdict.get("checks") or []:
        actual = c.get("actual")
        av = (
            f"{actual:.3f}"
            if isinstance(actual, (int, float)) and not isinstance(actual, bool)
            else "n/a"
        )
        mark = "PASS" if c.get("passed") else "FAIL"
        print(
            f"  [{mark}] {c['name']:<24} threshold {c['direction']} {c['threshold']:<6} | actual {av}"
        )
    overall = "GO ✅" if verdict.get("go") else "NO-GO ❌"
    print(f"  OVERALL: {overall}")


def render_chart(res, out_path: str) -> None:
    """Stitched OOS equity (gross vs net) + drawdown PNG — same matplotlib pattern as
    the statarb walk-forward (Agg backend, lazy import). Dev-only dependency."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    eq_n, eq_g = res.stitched_equity_net, res.stitched_equity_gross
    x = list(range(len(eq_n)))
    peak = eq_n[0]
    dd = []
    for v in eq_n:
        peak = max(peak, v)
        dd.append((v / peak - 1.0) * 100 if peak else 0.0)

    fig, (ax_eq, ax_dd) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    ax_eq.plot(x, eq_g, color="#c7e9c0", linewidth=1.2, label="gross")
    ax_eq.plot(x, eq_n, color="#238b45", linewidth=1.5, label="net")
    ax_eq.set_ylabel("Equity ($)")
    s = res.stitched_summary or {}
    go = "GO" if (res.verdict or {}).get("go") else "NO-GO"
    ax_eq.set_title(
        f"PEAD walk-forward stitched OOS [{go}] — net {_fmt_pct(s.get('net_return'))} "
        f"(gross {_fmt_pct(s.get('gross_return'))}) · net Sharpe {_fmt_num(s.get('net_sharpe'))} "
        f"· max DD {_fmt_dd(s.get('max_drawdown'))} · {s.get('n_windows')} folds"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("OOS calendar day (oldest → newest, folds stitched)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD walk-forward validation (dev-only).")
    ap.add_argument("--start", required=True, help="data range start YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="data range end YYYY-MM-DD")
    ap.add_argument("--train-days", type=int, default=252, help="IS window (trading days)")
    ap.add_argument("--test-days", type=int, default=126, help="OOS window (trading days)")
    ap.add_argument("--step-days", type=int, default=126, help="roll step (trading days)")
    ap.add_argument(
        "--objective",
        default="net_sharpe",
        choices=sorted(OBJECTIVES),
        help="IS selection objective",
    )
    ap.add_argument("--max-dd", type=float, default=0.25, help="max-drawdown bound for the verdict")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE, help="ticker list")
    ap.add_argument("--capital", type=float, default=None, help="initial capital (USD)")
    ap.add_argument(
        "--notional-pct", type=float, default=None, help="notional per event (× capital)"
    )
    ap.add_argument("--max-positions", type=int, default=None, help="cap concurrent positions")
    ap.add_argument(
        "--max-gross-exposure",
        type=float,
        default=None,
        help="cap total marked gross exposure to N× capital (e.g. 1.5); marginal entries "
        "sized to headroom, else skipped. None = uncapped.",
    )
    ap.add_argument(
        "--spy-hedge",
        action="store_true",
        help="ALSO evaluate a market-neutralized book: each day short SPY notional = "
        "the book's net exposure (beta-1). Default OFF (unhedged behavior unchanged).",
    )
    ap.add_argument("--slippage-bps", type=float, default=None)
    ap.add_argument("--commission-bps", type=float, default=None)
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--out", default="backtest_pead_wf.png", help="chart PNG path")
    ap.add_argument("--json", default=None, help="optional JSON result path")
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR, help="on-disk PRICE cache dir")
    ap.add_argument(
        "--earnings-cache-dir", default=EARNINGS_CACHE_DIR, help="on-disk EARNINGS cache dir"
    )
    ap.add_argument("--no-cache", action="store_true", help="bypass both on-disk caches")
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    if args.slippage_bps is not None:
        cost = CostModel(
            cost.commission_per_share, cost.commission_bps, args.slippage_bps, cost.min_commission
        )
    if args.commission_bps is not None:
        cost = CostModel(
            cost.commission_per_share, args.commission_bps, cost.slippage_bps, cost.min_commission
        )

    tickers = load_universe(args.universe_file)
    max_abs = settings.pead_max_abs_surprise

    # 1) EARNINGS events (EODHD, on-disk cached) → gated EarningsEvents.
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
        f"Earnings: {fstats['misses']} network, {fstats['hits']} cached | "
        f"{len(events)} gated events"
    )
    if not events:
        print("No gated events in range — nothing to validate (missing = reported, not guessed).")
        return

    # 2) PRICES via MarketDataService wrapped in the OFFLINE on-disk price cache.
    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    wf = PEADWalkForward(
        events=events,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark=args.benchmark,
        objective_name=args.objective,
        notional_pct=args.notional_pct,
        capital=args.capital,
        max_positions=args.max_positions,
        max_gross_exposure=args.max_gross_exposure,
        spy_hedge=args.spy_hedge,
        universe_source=os.path.basename(args.universe_file),
        universe_size=len(tickers),
    )
    print("Running walk-forward (first run fetches price histories, cached thereafter)…")
    res = wf.run(
        args.start,
        args.end,
        train_days=args.train_days,
        test_days=args.test_days,
        step_days=args.step_days,
        max_dd=args.max_dd,
    )

    print_report(res, res.objective)
    if len(res.stitched_equity_net) >= 2:
        render_chart(res, args.out)
    else:
        print("Not enough stitched OOS points to chart (need >= 2). Nothing fabricated.")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res.to_dict(), f, indent=2)
        print(f"Wrote JSON {args.json}")

    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(f"Price cache: {st['hits']} hits, {st['misses']} misses, {st['files']} files")


if __name__ == "__main__":
    main()
