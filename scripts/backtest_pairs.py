"""
scripts/backtest_pairs.py — OFFLINE, dev-only pairs backtest entrypoint.

Replays the pairs strategy point-in-time over a date range (real Polygon history
via get_closes_asof — no look-ahead), simulates fills with transaction costs, and
prints a gross-vs-net summary + writes an equity/drawdown chart (matplotlib, a
DEV dependency — the runtime image never imports this). Like the other scripts/
tools it is NOT part of live trading and is never run by the scheduler.

Run from the repo root (needs POLYGON_API_KEY in the env / .env):

    python scripts/backtest_pairs.py --start 2023-01-01 --end 2023-12-31
    python scripts/backtest_pairs.py --start 2023-01-01 --end 2023-12-31 \
        --slippage-bps 10 --out bt.png --json bt.json

CAVEATS (also printed in the summary): survivorship bias — the universe is the
fixed CANDIDATE_PAIRS list; Polygon closes are split/dividend back-adjusted; the
macro regime overlay is not replayed (assumes risk_on).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from backtest.engine import PairsBacktester  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402


def _fmt_pct(x):
    return f"{x * 100:+.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _fmt_num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _fmt_dd(x):
    # max_drawdown is a positive magnitude; render it as a negative percent.
    return (
        f"-{abs(x) * 100:.2f}%"
        if isinstance(x, (int, float)) and not isinstance(x, bool)
        else "n/a"
    )


def _fmt_rate(x):
    return f"{x * 100:.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def print_summary(s: dict) -> None:
    g = s.get("gross") or {}
    print("\n" + "=" * 60)
    print("PAIRS BACKTEST — net of costs (gross in parentheses)")
    print("=" * 60)
    print(
        f"Days: {s.get('n_days')} | Round-trips: {s.get('n_round_trips')} | "
        f"Universe pairs: {s.get('universe_pairs')}"
    )
    print(
        f"Initial: ${s.get('initial_capital'):,.0f} | "
        f"Final net: ${(s.get('final_equity_net') or 0):,.0f} | "
        f"Total costs: ${s.get('total_costs') or 0:,.2f}"
    )
    print(
        f"Total return: {_fmt_pct(s.get('total_return'))} " f"({_fmt_pct(g.get('total_return'))})"
    )
    print(
        f"Sharpe: {_fmt_num(s.get('sharpe'))} ({_fmt_num(g.get('sharpe'))}) | "
        f"Sortino: {_fmt_num(s.get('sortino'))}"
    )
    print(
        f"Max drawdown: {_fmt_dd(s.get('max_drawdown'))} "
        f"({_fmt_dd(g.get('max_drawdown'))}) | Calmar: {_fmt_num(s.get('calmar'))}"
    )
    print(
        f"Win rate: {_fmt_rate(s.get('win_rate'))} | "
        f"Profit factor: {_fmt_num(s.get('profit_factor'))}"
    )
    print(
        f"vs {s.get('benchmark_symbol')}: beta {_fmt_num(s.get('beta'))} | "
        f"alpha {_fmt_pct(s.get('alpha'))} | IR {_fmt_num(s.get('information_ratio'))}"
    )
    print("-" * 60)
    for n in s.get("notes") or []:
        print(f"  · {n}")
    print("=" * 60)


def render_chart(res, out_path: str) -> None:
    """Equity (net vs gross) + drawdown PNG — same matplotlib pattern as
    scripts/equity_chart.py (Agg backend, lazy import)."""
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
        f"Pairs backtest — net {_fmt_pct(s.get('total_return'))} "
        f"(gross {_fmt_pct((s.get('gross') or {}).get('total_return'))}) · "
        f"Sharpe {_fmt_num(s.get('sharpe'))} · "
        f"max DD {_fmt_dd(s.get('max_drawdown'))} · costs ${s.get('total_costs') or 0:,.0f}"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("Business day (oldest → newest)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE pairs backtest (dev-only).")
    ap.add_argument("--start", required=True, help="start date YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="end date YYYY-MM-DD")
    ap.add_argument("--capital", type=float, default=None, help="initial capital (USD)")
    ap.add_argument("--notional-pct", type=float, default=None, help="gross notional per pair")
    ap.add_argument("--slippage-bps", type=float, default=None)
    ap.add_argument("--commission-bps", type=float, default=None)
    ap.add_argument("--z-entry", type=float, default=None)
    ap.add_argument("--z-exit", type=float, default=None)
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--out", default="backtest_pairs.png", help="chart PNG path")
    ap.add_argument("--json", default=None, help="optional JSON summary path")
    ap.add_argument(
        "--cache-dir", default=DEFAULT_CACHE_DIR, help="on-disk price cache dir (offline)"
    )
    ap.add_argument("--no-cache", action="store_true", help="bypass the on-disk price cache")
    args = ap.parse_args()

    settings = get_settings()
    if args.capital is not None:
        settings.backtest_initial_capital = args.capital
    if args.notional_pct is not None:
        settings.backtest_position_notional_pct = args.notional_pct

    cost = CostModel.from_settings(settings)
    if args.slippage_bps is not None:
        cost = CostModel(
            cost.commission_per_share, cost.commission_bps, args.slippage_bps, cost.min_commission
        )
    if args.commission_bps is not None:
        cost = CostModel(
            cost.commission_per_share, args.commission_bps, cost.slippage_bps, cost.min_commission
        )

    # OFFLINE on-disk cache so reruns don't re-hit Polygon (live path unaffected —
    # the wrapper is constructed only here). First full run pays the one-time fetch.
    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    bt = PairsBacktester(
        market_data=md,
        settings=settings,
        cost_model=cost,
        z_entry=args.z_entry,
        z_exit=args.z_exit,
        benchmark=args.benchmark,
    )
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

    if not args.no_cache:
        st = md.stats()
        print(
            f"Price cache: {st['hits']} hits, {st['misses']} misses, "
            f"{st['files']} files in {args.cache_dir}"
        )


if __name__ == "__main__":
    main()
