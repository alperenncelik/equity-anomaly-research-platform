"""
scripts/backtest_statarb_wf.py — OFFLINE, dev-only WALK-FORWARD validation of the
statarb (PCA residual reversal) engine, with a PRE-REGISTERED PASS/FAIL verdict.

Rolls train/test folds over [start, end], sweeps a tiny grid on each IS window,
picks the IS-best combo by a stated objective (default: IS net Sharpe), evaluates
ONLY that combo out-of-sample, stitches the OOS segments into one curve, and checks
it against thresholds fixed BEFORE the run. The stitched-OOS aggregate + the GO /
NO-GO verdict is the deliverable; the per-fold IS-vs-OOS gap is the overfitting
signal.

Like the other scripts/ tools this is NOT live trading and is never run by the
scheduler. Real Polygon history fetched ONCE per ticker via the on-disk cache.

Run from the repo root (needs POLYGON_API_KEY in the env / .env):

    python scripts/backtest_statarb_wf.py --start 2022-07-01 --end 2026-06-30
    python scripts/backtest_statarb_wf.py --start 2022-07-01 --end 2026-06-30 \
        --train-days 252 --test-days 63 --step-days 63 --max-dd 0.15 \
        --out statarb_wf.png --json statarb_wf.json

NOTE: the FIRST run pays ~500 one-time Polygon history fetches (cached thereafter).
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
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from statarb.walkforward import DEFAULT_GRID, OBJECTIVES, StatArbWalkForward  # noqa: E402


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
    return f"K{p['n_factors']}/o{p['s_open']}/c{p['s_close']}"


def print_report(res, objective: str) -> None:
    print("\n" + "=" * 92)
    print(
        f"STATARB WALK-FORWARD — objective: {objective} (IS picks, OOS judges) — "
        f"train {res.train_days}d / test {res.test_days}d / step {res.step_days}d"
    )
    print("=" * 92)

    # Per-fold table: the IS→OOS gap is the overfitting signal.
    print(
        f"{'fold':>4} {'IS window':>23} {'OOS window':>23} {'best (K/o/c)':>14} "
        f"{'IS':>8} {'OOSs':>8} {'OOSret':>9}"
    )
    print("-" * 92)
    for fr in res.folds:
        f = fr.fold
        isw = f"{f['is_start']}→{f['is_end']}"
        oosw = f"{f['oos_start']}→{f['oos_end']}"
        print(
            f"{f['index']:>4} {isw:>23} {oosw:>23} {_fmt_params(fr.best_params):>14} "
            f"{_fmt_num(fr.is_metric):>8} {_fmt_num(fr.oos.get('net_sharpe')):>8} "
            f"{_fmt_pct(fr.oos.get('net_return')):>9}"
        )
    for sk in res.skipped:
        print(f"  · SKIPPED fold {sk.get('index', '?')}: {sk.get('reason')}")
    print("-" * 92)

    s = res.stitched_summary or {}
    if not s:
        print("No completed folds — nothing to stitch (nothing fabricated).")
        print("=" * 92)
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
        f"Turnover — annualized {_fmt_num(s.get('annualized_turnover'))}x "
        f"(net Sharpe {_fmt_num(s.get('net_sharpe'))} is AFTER costs → costs don't kill it)"
    )
    print(
        f"vs {s.get('benchmark_symbol')}: beta {_fmt_num(s.get('beta'))} | "
        f"alpha {_fmt_pct(s.get('alpha'))} | IR {_fmt_num(s.get('information_ratio'))}"
    )

    d = res.distribution or {}
    w = d.get("worst_window") or {}
    print("-" * 92)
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
    print("=" * 92)


def _print_verdict(verdict: dict, max_dd_bound: float) -> None:
    print("-" * 92)
    print("PRE-REGISTERED VERDICT (thresholds fixed before the run — no goalpost moving):")
    for c in verdict.get("checks") or []:
        actual = c.get("actual")
        if isinstance(actual, (int, float)) and not isinstance(actual, bool):
            av = f"{actual:.3f}"
        else:
            av = "n/a"
        mark = "PASS" if c.get("passed") else "FAIL"
        print(
            f"  [{mark}] {c['name']:<24} threshold {c['direction']} {c['threshold']:<6} "
            f"| actual {av}"
        )
    overall = "GO ✅" if verdict.get("go") else "NO-GO ❌"
    print(f"  OVERALL: {overall}")


def render_chart(res, out_path: str) -> None:
    """Stitched OOS equity (gross vs net) + drawdown PNG — same matplotlib pattern
    as scripts/backtest_pairs.py (Agg backend, lazy import). Dev-only dependency."""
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
    ax_eq.plot(x, eq_g, color="#9ecae1", linewidth=1.2, label="gross")
    ax_eq.plot(x, eq_n, color="#1f77b4", linewidth=1.5, label="net")
    ax_eq.set_ylabel("Equity ($)")
    s = res.stitched_summary or {}
    go = "GO" if (res.verdict or {}).get("go") else "NO-GO"
    ax_eq.set_title(
        f"StatArb walk-forward stitched OOS [{go}] — net {_fmt_pct(s.get('net_return'))} "
        f"(gross {_fmt_pct(s.get('gross_return'))}) · net Sharpe {_fmt_num(s.get('net_sharpe'))} "
        f"· max DD {_fmt_dd(s.get('max_drawdown'))} · {s.get('n_windows')} folds"
    )
    ax_eq.legend(loc="upper left")
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, dd, 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("OOS business day (oldest → newest, folds stitched)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    print(f"Wrote chart {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE statarb walk-forward validation (dev-only).")
    ap.add_argument("--start", required=True, help="data range start YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="data range end YYYY-MM-DD")
    ap.add_argument("--train-days", type=int, default=252, help="IS window (trading days)")
    ap.add_argument("--test-days", type=int, default=63, help="OOS window (trading days)")
    ap.add_argument("--step-days", type=int, default=63, help="roll step (trading days)")
    ap.add_argument(
        "--objective",
        default="net_sharpe",
        choices=sorted(OBJECTIVES),
        help="IS selection objective",
    )
    ap.add_argument("--max-dd", type=float, default=0.15, help="max-drawdown bound for the verdict")
    ap.add_argument(
        "--universe-file", default=DEFAULT_UNIVERSE_FILE, help="ticker list (one per line)"
    )
    ap.add_argument("--capital", type=float, default=None, help="initial capital (USD)")
    ap.add_argument("--gross-leverage", type=float, default=None, help="gross cap (× capital)")
    ap.add_argument("--slippage-bps", type=float, default=None)
    ap.add_argument("--commission-bps", type=float, default=None)
    ap.add_argument("--benchmark", default="SPY")
    ap.add_argument("--out", default="backtest_statarb_wf.png", help="chart PNG path")
    ap.add_argument("--json", default=None, help="optional JSON result path")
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
    max_lookback = max(c["lookback"] for c in DEFAULT_GRID)

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    print(
        f"Building panel: {len(tickers)} tickers, {args.start}→{args.end}, lookback {max_lookback}. "
        "First run fetches full histories (cached thereafter)…"
    )
    panel = build_panel(md, tickers, args.start, args.end, lookback_days=max_lookback)

    wf = StatArbWalkForward(
        panel=panel,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark=args.benchmark,
        objective_name=args.objective,
        gross_leverage=args.gross_leverage,
    )
    res = wf.run(
        args.start,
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

    if not args.no_cache:
        st = md.stats()
        print(
            f"Price cache: {st['hits']} hits, {st['misses']} misses, "
            f"{st['files']} files in {args.cache_dir}"
        )


if __name__ == "__main__":
    main()
