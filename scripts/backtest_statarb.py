"""
scripts/backtest_statarb.py — OFFLINE, dev-only statistical-arbitrage backtest
(PCA residual reversal, Avellaneda-Lee 2010 style). PHASE 0 proof-of-edge: does
residual reversal have NET-of-cost edge over a fixed liquid universe?

Like scripts/backtest_pairs.py this is NOT part of live trading and is never run
by the scheduler. It fetches each ticker's FULL close history ONCE via
MarketDataService (wrapped in the on-disk cache), builds an aligned returns panel,
runs the daily-rebalanced dollar-neutral book, and prints a gross-vs-NET summary +
survivorship/point-in-time caveats, writing an equity/drawdown PNG (matplotlib, a
DEV dependency the runtime image never imports).

Run from the repo root (needs POLYGON_API_KEY in the env / .env):

    python scripts/backtest_statarb.py --start 2022-07-01 --end 2026-06-30
    python scripts/backtest_statarb.py --start 2022-07-01 --end 2026-06-30 \
        --lookback 252 --n-factors 15 --s-open 1.25 --s-close 0.5 \
        --slippage-bps 10 --out statarb.png --json statarb.json

NOTE: the FIRST run pays ~500 one-time Polygon history fetches (cached on disk
thereafter, so reruns are fast). Walk-forward validation is the next step.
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
from connectors.market_data import get_market_data_service  # noqa: E402
from statarb.data_panel import build_panel  # noqa: E402
from statarb.engine import StatArbBacktester  # noqa: E402
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402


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
    g = s.get("gross") or {}
    cfg = s.get("config") or {}
    print("\n" + "=" * 64)
    print("STATARB BACKTEST — PCA residual reversal — net of costs (gross in parens)")
    print("=" * 64)
    print(
        f"Days: {s.get('n_days')} | Round-trips: {s.get('n_round_trips')} | "
        f"Universe: {s.get('n_universe')} (dropped {s.get('n_dropped')})"
    )
    print(
        f"Config: lookback {cfg.get('lookback_days')} | factors {cfg.get('n_factors')} | "
        f"s_open {cfg.get('s_open')} | s_close {cfg.get('s_close')} | "
        f"gross {cfg.get('gross_leverage')}x"
    )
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
        f"Max drawdown: {_fmt_dd(s.get('max_drawdown'))} "
        f"({_fmt_dd(g.get('max_drawdown'))}) | Calmar: {_fmt_num(s.get('calmar'))}"
    )
    print(
        f"Avg daily turnover: {_fmt_rate(s.get('avg_daily_turnover'))} | "
        f"Annualized: {_fmt_num(s.get('annualized_turnover'))}x"
    )
    print(
        f"Win rate: {_fmt_rate(s.get('win_rate'))} | "
        f"Profit factor: {_fmt_num(s.get('profit_factor'))}"
    )
    print(
        f"vs {s.get('benchmark_symbol')}: beta {_fmt_num(s.get('beta'))} | "
        f"alpha {_fmt_pct(s.get('alpha'))} | IR {_fmt_num(s.get('information_ratio'))}"
    )
    print("-" * 64)
    for n in s.get("notes") or []:
        print(f"  · {n}")
    print("=" * 64)


def render_chart(res, out_path: str) -> None:
    """Equity (net vs gross) + drawdown PNG — same matplotlib pattern as
    scripts/backtest_pairs.py (Agg backend, lazy import)."""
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
    ax_eq.plot(x, eq_gross, color="#9ecae1", linewidth=1.2, label="gross")
    ax_eq.plot(x, eq_net, color="#1f77b4", linewidth=1.5, label="net")
    ax_eq.set_ylabel("Equity ($)")
    s = res.summary
    ax_eq.set_title(
        f"StatArb (PCA residual reversal) — net {_fmt_pct(s.get('total_return'))} "
        f"(gross {_fmt_pct((s.get('gross') or {}).get('total_return'))}) · "
        f"Sharpe {_fmt_num(s.get('sharpe'))} · max DD {_fmt_dd(s.get('max_drawdown'))} · "
        f"costs ${s.get('total_costs') or 0:,.0f}"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("Rebalance day (oldest → newest)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE statarb backtest (dev-only).")
    ap.add_argument("--start", required=True, help="start date YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="end date YYYY-MM-DD")
    ap.add_argument(
        "--universe-file", default=DEFAULT_UNIVERSE_FILE, help="ticker list (one per line)"
    )
    ap.add_argument("--capital", type=float, default=None, help="initial capital (USD)")
    ap.add_argument("--lookback", type=int, default=None, help="PCA/OU trailing window (days)")
    ap.add_argument("--n-factors", type=int, default=None, help="PCA factors kept")
    ap.add_argument("--s-open", type=float, default=None, help="|s| entry threshold")
    ap.add_argument("--s-close", type=float, default=None, help="|s| exit threshold")
    ap.add_argument("--gross-leverage", type=float, default=None, help="gross cap (× capital)")
    ap.add_argument("--slippage-bps", type=float, default=None)
    ap.add_argument("--commission-bps", type=float, default=None)
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--out", default="backtest_statarb.png", help="chart PNG path")
    ap.add_argument("--json", default=None, help="optional JSON summary path")
    ap.add_argument(
        "--cache-dir", default=DEFAULT_CACHE_DIR, help="on-disk price cache dir (offline)"
    )
    ap.add_argument("--no-cache", action="store_true", help="bypass the on-disk price cache")
    args = ap.parse_args()

    settings = get_settings()
    if args.capital is not None:
        settings.statarb_initial_capital = args.capital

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
    lookback = args.lookback if args.lookback is not None else settings.statarb_lookback_days

    # OFFLINE on-disk cache so reruns don't re-hit Polygon (live path unaffected).
    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    print(
        f"Building panel: {len(tickers)} tickers, {args.start}→{args.end}, lookback {lookback}. "
        "First run fetches full histories (cached thereafter)…"
    )
    panel = build_panel(md, tickers, args.start, args.end, lookback_days=lookback)

    bt = StatArbBacktester(
        panel=panel,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark=args.benchmark,
        universe_source=os.path.basename(args.universe_file),
        lookback=args.lookback,
        n_factors=args.n_factors,
        s_open=args.s_open,
        s_close=args.s_close,
        gross_leverage=args.gross_leverage,
    )
    res = bt.run(args.start)

    print_summary(res.summary)
    if len(res.equity_net) >= 2:
        render_chart(res, args.out)
    else:
        print("Not enough equity points to chart (need >= 2). Nothing fabricated.")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res.to_dict(), f, indent=2)
        print(f"Wrote JSON {args.json}")

    if not args.no_cache:
        st = md.stats()
        print(
            f"Price cache: {st['hits']} hits, {st['misses']} misses, "
            f"{st['files']} files in {args.cache_dir}"
        )


if __name__ == "__main__":
    main()
