"""scripts/backtest_pead.py — OFFLINE, dev-only EVENT-DRIVEN PEAD backtest
(base-edge, EPS-surprise only). PROOF-OF-EDGE: does the raw EPS-surprise Post-
Earnings Announcement Drift signal have NET-OF-COST edge, before any filter or ML?

Like scripts/backtest_statarb.py this is NOT part of live trading and is never run
by the scheduler. It pulls each ticker's earnings events over the range via the
EODHD connector (on-disk cached), gates them with the LIVE strategy's surprise
rules, then runs the daily point-in-time engine (get_closes_asof — no look-ahead),
printing a gross-vs-NET summary + survivorship/point-in-time caveats and writing an
equity/drawdown PNG (matplotlib, a DEV dependency the runtime image never imports).

Run from the repo root (needs EODHD_API_KEY for earnings + POLYGON_API_KEY for
prices in the env / .env):

    python scripts/backtest_pead.py --start 2022-01-01 --end 2026-06-30
    python scripts/backtest_pead.py --start 2022-01-01 --end 2026-06-30 \
        --surprise-threshold 0.02 --hold-days 10 --slippage-bps 10 \
        --out pead.png --json pead.json

NOTE: the first run pays the one-time EODHD + Polygon history fetches (cached on
disk thereafter, so reruns are network-free).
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
from peadbt.engine import PEADBacktester  # noqa: E402
from peadbt.events import DEFAULT_CACHE_DIR as EARNINGS_CACHE_DIR  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402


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
    return f"{x * 100:.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def print_summary(s: dict) -> None:
    cfg = s.get("config") or {}
    g = s.get("gross") or {}
    sk = s.get("skipped") or {}
    print("\n" + "=" * 66)
    print("PEAD BACKTEST — EPS-surprise drift (base edge) — net of costs (gross in parens)")
    print("=" * 66)
    print(
        f"Universe: {s.get('universe_size')} ({s.get('universe_source')}) | "
        f"Days: {s.get('n_days')}"
    )
    print(
        f"Events: {s.get('n_events_total')} gated | Signals: {s.get('n_signals')} | "
        f"Trades: {s.get('n_round_trips')} (long {s.get('n_long')} / short {s.get('n_short')})"
    )
    print(
        f"Skipped — below thr: {sk.get('below_threshold')} | out-of-range: "
        f"{sk.get('entry_out_of_range')} | no close: {sk.get('no_tradable_close')} | "
        f"at capacity: {sk.get('at_capacity')}"
    )
    print(
        f"Config: threshold {cfg.get('surprise_threshold')} | hold {cfg.get('hold_days')}d | "
        f"notional {_fmt_rate(cfg.get('notional_pct'))} | max_pos {cfg.get('max_positions')} | "
        f"max|surp| {cfg.get('max_abs_surprise')}"
    )
    print(
        f"Avg |surprise|: {_fmt_rate(s.get('avg_abs_surprise'))} | "
        f"Max concurrent: {s.get('max_concurrent_positions')} | "
        f"Avg gross exposure: {_fmt_rate(s.get('avg_gross_exposure_pct'))}"
    )
    print("-" * 66)
    print(
        f"Initial: ${s.get('initial_capital'):,.0f} | "
        f"Final net: ${(s.get('final_equity_net') or 0):,.0f} | "
        f"Total costs: ${s.get('total_costs') or 0:,.2f}"
    )
    print(f"Total return: {_fmt_pct(s.get('total_return'))} ({_fmt_pct(g.get('total_return'))})")
    print(
        f"Sharpe: {_fmt_num(s.get('sharpe'))} ({_fmt_num(g.get('sharpe'))}) | "
        f"Sortino: {_fmt_num(s.get('sortino'))}"
    )
    print(
        f"Max drawdown: {_fmt_dd(s.get('max_drawdown'))} ({_fmt_dd(g.get('max_drawdown'))}) | "
        f"Calmar: {_fmt_num(s.get('calmar'))}"
    )
    print(
        f"Win rate: {_fmt_rate(s.get('win_rate'))} | Profit factor: {_fmt_num(s.get('profit_factor'))}"
    )
    print(
        f"vs {s.get('benchmark_symbol')}: beta {_fmt_num(s.get('beta'))} | "
        f"alpha {_fmt_pct(s.get('alpha'))} | IR {_fmt_num(s.get('information_ratio'))}"
    )
    print("-" * 66)
    for n in s.get("notes") or []:
        print(f"  · {n}")
    print("=" * 66)


def render_chart(res, out_path: str) -> None:
    """Equity (net vs gross) + drawdown PNG — same matplotlib pattern as the statarb
    backtest (Agg backend, lazy import; a DEV-only dependency)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    eq_net, eq_gross = res.equity_net, res.equity_gross
    x = list(range(len(eq_net)))
    peak = eq_net[0]
    dd = []
    for v in eq_net:
        peak = max(peak, v)
        dd.append((v / peak - 1.0) * 100 if peak else 0.0)

    fig, (ax_eq, ax_dd) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    ax_eq.plot(x, eq_gross, color="#c7e9c0", linewidth=1.2, label="gross")
    ax_eq.plot(x, eq_net, color="#238b45", linewidth=1.5, label="net")
    ax_eq.set_ylabel("Equity ($)")
    s = res.summary
    ax_eq.set_title(
        f"PEAD (EPS-surprise drift) — net {_fmt_pct(s.get('total_return'))} "
        f"(gross {_fmt_pct((s.get('gross') or {}).get('total_return'))}) · "
        f"Sharpe {_fmt_num(s.get('sharpe'))} · {s.get('n_round_trips')} trades · "
        f"costs ${s.get('total_costs') or 0:,.0f}"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("Trading day (oldest → newest)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE event-driven PEAD backtest (dev-only).")
    ap.add_argument("--start", default="2022-01-01", help="start date YYYY-MM-DD")
    ap.add_argument("--end", default="2026-06-30", help="end date YYYY-MM-DD")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE, help="ticker list")
    ap.add_argument("--capital", type=float, default=None, help="initial capital (USD)")
    ap.add_argument(
        "--surprise-threshold",
        type=float,
        default=None,
        help="min |EPS surprise| to trade (default settings.pead_surprise_threshold=0.0)",
    )
    ap.add_argument("--hold-days", type=int, default=None, help="holding horizon (trading days)")
    ap.add_argument(
        "--notional-pct", type=float, default=None, help="notional per event (× capital)"
    )
    ap.add_argument(
        "--max-positions",
        type=int,
        default=None,
        help="cap concurrent positions (default uncapped)",
    )
    ap.add_argument("--slippage-bps", type=float, default=None)
    ap.add_argument("--commission-bps", type=float, default=None)
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--out", default="backtest_pead.png", help="chart PNG path")
    ap.add_argument("--json", default=None, help="optional JSON summary path")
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
    print(
        f"Fetching earnings: {len(tickers)} tickers, {args.start}→{args.end} "
        f"(cached in {args.earnings_cache_dir})…"
    )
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
        f"{len(events)} gated events from {len(tickers)} tickers"
    )
    if not events:
        print("No gated events in range — nothing to backtest (missing = reported, not guessed).")
        return

    # 2) PRICES via MarketDataService, wrapped in the OFFLINE on-disk price cache.
    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    bt = PEADBacktester(
        market_data=md,
        settings=settings,
        events=events,
        cost_model=cost,
        benchmark=args.benchmark,
        surprise_threshold=args.surprise_threshold,
        hold_days=args.hold_days,
        notional_pct=args.notional_pct,
        capital=args.capital,
        max_positions=args.max_positions,
        universe_source=os.path.basename(args.universe_file),
        universe_size=len(tickers),
    )
    print("Running point-in-time engine (first run fetches price histories, cached thereafter)…")
    res = bt.run(args.start, args.end)

    print_summary(res.summary)
    if len(res.equity_net) >= 2:
        render_chart(res, args.out)
    else:
        print("Not enough equity points to chart (need >= 2). Nothing fabricated.")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res.to_dict(), f, indent=2)
        print(f"Wrote JSON {args.json}")

    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(
            f"Price cache: {st['hits']} hits, {st['misses']} misses, "
            f"{st['files']} files in {args.cache_dir}"
        )


if __name__ == "__main__":
    main()
