"""
scripts/equity_chart.py — offline, dev-only paper PnL / drawdown chart.

Renders the account equity curve and its drawdown to a PNG using matplotlib
(a DEV dependency — see requirements-dev.txt; never imported by the runtime
scheduler/image). The equity series comes from the SAME source the performance
report uses: analytics.performance.get_equity_curve() — Alpaca's portfolio-history
endpoint when available, otherwise the journal's daily snapshots. Nothing is
fabricated: with fewer than two equity points the script prints why and exits.

Run from the repo root:

    python scripts/equity_chart.py                 # auto source, ./equity_chart.png
    python scripts/equity_chart.py --source journal --out /tmp/pnl.png
    python scripts/equity_chart.py --source alpaca  # force the broker endpoint
"""

from __future__ import annotations

import argparse
import os
import sys

# Allow running directly (`python scripts/equity_chart.py`) — put the repo root on
# sys.path so the project packages import the same way they do under pytest.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.performance import get_equity_curve  # noqa: E402
from analytics.trade_journal import get_journal  # noqa: E402


def _drawdown(equity: list[float]) -> list[float]:
    """Running drawdown as a fraction (≤ 0): equity / running-peak − 1."""
    out: list[float] = []
    peak = equity[0]
    for v in equity:
        peak = max(peak, v)
        out.append((v / peak - 1.0) if peak else 0.0)
    return out


def _load_equity(source: str) -> list[float]:
    journal = get_journal()
    if source == "journal":
        return [r["equity"] for r in journal.equity_curve() if r["equity"] is not None]
    # auto / alpaca → go through get_equity_curve so the Alpaca endpoint is
    # preferred, with the journal as the fallback (auto). "alpaca" forces the
    # broker (no journal fallback) so you can confirm the endpoint works.
    from connectors.brokers import get_broker

    broker = get_broker()
    if source == "alpaca":
        hist = broker.get_portfolio_history()
        return [float(x) for x in (hist or []) if x is not None]
    return get_equity_curve(journal, broker)


def main() -> None:
    ap = argparse.ArgumentParser(description="Render a paper PnL / drawdown chart (dev-only).")
    ap.add_argument(
        "--source",
        choices=("auto", "alpaca", "journal"),
        default="auto",
        help="equity source (default: auto — Alpaca then journal fallback)",
    )
    ap.add_argument("--out", default="equity_chart.png", help="output PNG path")
    args = ap.parse_args()

    equity = _load_equity(args.source)
    if len(equity) < 2:
        print(
            f"Not enough equity history to chart (have {len(equity)} point(s), need ≥2) "
            f"from source={args.source!r}. Nothing fabricated."
        )
        return

    # Import matplotlib lazily with a headless backend so the script needs no
    # display and the dependency is only required when actually charting.
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    dd = _drawdown(equity)
    x = list(range(len(equity)))
    total_ret = equity[-1] / equity[0] - 1.0
    max_dd = min(dd)

    fig, (ax_eq, ax_dd) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    ax_eq.plot(x, equity, color="#1f77b4", linewidth=1.5)
    ax_eq.set_ylabel("Equity ($)")
    ax_eq.set_title(
        f"Paper PnL — {len(equity)} obs · total {total_ret * 100:+.2f}% · "
        f"max DD {max_dd * 100:.2f}% (source: {args.source})"
    )
    ax_eq.grid(True, alpha=0.3)

    ax_dd.fill_between(x, [d * 100 for d in dd], 0, color="#d62728", alpha=0.4)
    ax_dd.set_ylabel("Drawdown (%)")
    ax_dd.set_xlabel("Observation (oldest → newest)")
    ax_dd.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(args.out, dpi=120)
    print(f"Wrote {args.out} ({len(equity)} equity points, source={args.source}).")


if __name__ == "__main__":
    main()
