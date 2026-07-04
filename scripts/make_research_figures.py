"""scripts/make_research_figures.py — regenerate docs/figures/ from the committed
results/*.json (offline, dev-only). Every figure is derived purely from a committed
artifact, so it traces to the same evidence as the log tables. Consistent styling.

    python scripts/make_research_figures.py
"""

from __future__ import annotations

import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "results")
FIGURES = os.path.join(ROOT, "docs", "figures")

RED, GREEN, BLUE, GREY, PURPLE = "#d62728", "#2ca02c", "#1f77b4", "#9ecae1", "#6a51a3"


def _load(name: str) -> dict:
    with open(os.path.join(RESULTS, name)) as f:
        return json.load(f)


def _rebased(eq: list[float]) -> list[float]:
    b = eq[0] if eq and eq[0] else 1.0
    return [v / b * 100.0 for v in eq]


def _finish(fig, ax, source: str, path: str) -> None:
    ax.grid(True, alpha=0.3)
    fig.text(0.01, 0.01, f"source: results/{source}", fontsize=7, color="#666")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"wrote {os.path.relpath(path, ROOT)}")


def fig_pairs():
    d = _load("pairs_walkforward.json")
    eq = d.get("stitched_equity_net") or []
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(range(len(eq)), _rebased(eq), color=RED, lw=1.6)
    ax.axhline(100, color="#999", lw=0.8, ls="--")
    ax.set_title(
        "Pairs — walk-forward stitched OOS equity → NO EDGE "
        f"(net Sharpe {d['stitched_summary']['sharpe']:.2f}, "
        f"{d['stitched_summary']['total_return'] * 100:+.1f}%)"
    )
    ax.set_xlabel("OOS trading day (folds stitched)")
    ax.set_ylabel("equity (rebased = 100)")
    _finish(
        fig, ax, "pairs_walkforward.json", os.path.join(FIGURES, "01_pairs_walkforward_equity.png")
    )


def fig_statarb():
    d = _load("statarb_walkforward.json")
    n = d["stitched_equity_net"]
    g = d["stitched_equity_gross"]
    s = d["stitched_summary"]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(range(len(g)), _rebased(g), color=GREY, lw=1.3, label="gross")
    ax.plot(range(len(n)), _rebased(n), color=RED, lw=1.6, label="net")
    ax.axhline(100, color="#999", lw=0.8, ls="--")
    ax.set_title(
        "Stat-arb (PCA residual reversal) — walk-forward stitched OOS → NO-GO "
        f"(net Sharpe {s['net_sharpe']:.2f}, gross {s['gross_sharpe']:.2f})"
    )
    ax.set_xlabel("OOS trading day (folds stitched)")
    ax.set_ylabel("equity (rebased = 100)")
    ax.legend(loc="upper right")
    _finish(
        fig,
        ax,
        "statarb_walkforward.json",
        os.path.join(FIGURES, "02_statarb_walkforward_equity.png"),
    )


def fig_long_capped_vs_diversified():
    cap = _load("pead_long_walkforward_capped.json")
    div = _load("pead_long_walkforward_diversified.json")
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(
        range(len(cap["stitched_equity_net"])),
        _rebased(cap["stitched_equity_net"]),
        color=BLUE,
        lw=1.4,
        label=f"1.5× hard cap (Sharpe {cap['stitched_summary']['net_sharpe']:.2f})",
    )
    ax.plot(
        range(len(div["stitched_equity_net"])),
        _rebased(div["stitched_equity_net"]),
        color=GREEN,
        lw=1.7,
        label=f"diversified 0.01 (Sharpe {div['stitched_summary']['net_sharpe']:.2f})",
    )
    ax.axhline(100, color="#999", lw=0.8, ls="--")
    ax.set_title("PEAD long — sizing: hard gross cap vs diversified per-position delever (WF OOS)")
    ax.set_xlabel("OOS trading day (folds stitched)")
    ax.set_ylabel("equity (rebased = 100)")
    ax.legend(loc="upper left")
    _finish(
        fig,
        ax,
        "pead_long_walkforward_{capped,diversified}.json",
        os.path.join(FIGURES, "03_pead_long_capped_vs_diversified.png"),
    )


def fig_long_hedged_collapse():
    d = _load("pead_long_walkforward_hedged.json")
    un = d["stitched_equity_net"]
    he = d["stitched_equity_hedged"]
    hs = d["hedged_summary"]
    ss = d["stitched_summary"]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(
        range(len(un)),
        _rebased(un),
        color=GREEN,
        lw=1.6,
        label=f"unhedged (Sharpe {ss['net_sharpe']:.2f}, β +{d['market_split']['beta']:.2f})",
    )
    ax.plot(
        range(len(he)),
        _rebased(he),
        color=RED,
        lw=1.6,
        label=f"β1 SPY-hedged (Sharpe {hs['net_sharpe']:.2f})",
    )
    ax.axhline(100, color="#999", lw=0.8, ls="--")
    ax.set_title("PEAD long — the 'edge' was BULL BETA: hedging the market collapses it (WF OOS)")
    ax.set_xlabel("OOS trading day (folds stitched)")
    ax.set_ylabel("equity (rebased = 100)")
    ax.legend(loc="upper left")
    _finish(
        fig,
        ax,
        "pead_long_walkforward_hedged.json",
        os.path.join(FIGURES, "04_pead_long_hedged_collapse.png"),
    )


def fig_short_borrow_sweep():
    d = _load("pead_short_borrow_stress.json")
    lv = d["diag1_flat_sweep"]["levels"]
    bps = [r["bps"] for r in lv]
    sh = [r["net_sharpe"] for r in lv]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(bps, sh, color=PURPLE, lw=1.8, marker="o")
    ax.axhline(0.3, color=RED, lw=1.0, ls="--", label="pre-registered bar (Sharpe 0.3)")
    ax.set_title(
        "PEAD short (market-neutral) — borrow stress: net Sharpe vs flat borrow → GO to ≥750 bps"
    )
    ax.set_xlabel("assumed borrow (bps/yr on short notional — a disclosed stress assumption)")
    ax.set_ylabel("stitched-OOS net Sharpe")
    ax.set_ylim(0, max(sh) * 1.1)
    ax.legend(loc="lower left")
    _finish(
        fig,
        ax,
        "pead_short_borrow_stress.json",
        os.path.join(FIGURES, "05_pead_short_borrow_sweep.png"),
    )


def fig_short_regime_buckets():
    d = _load("pead_short_regime_robustness.json")
    fam = d["families"]
    order = [
        ("2022 bear", fam["calendar"]["bear_2022"]),
        ("2023-26 bull", fam["calendar"]["bull_2023on"]),
        ("SPY<200MA", fam["trend"]["spy_below_200ma"]),
        ("SPY>200MA", fam["trend"]["spy_above_200ma"]),
        ("high vol", fam["vol"]["high_vol"]),
        ("low vol", fam["vol"]["low_vol"]),
    ]
    labels = [o[0] for o in order]
    means = [o[1]["mean_daily"] * 1e4 for o in order]  # bps/day
    colors = [GREEN if m > 0 else RED for m in means]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    bars = ax.bar(labels, means, color=colors)
    for b, o in zip(bars, order):
        s = o[1]["net_sharpe"]
        ax.text(
            b.get_x() + b.get_width() / 2,
            b.get_height(),
            f"S={s:.2f}" if s is not None else "",
            ha="center",
            va="bottom" if b.get_height() >= 0 else "top",
            fontsize=8,
        )
    ax.axhline(0, color="#333", lw=0.8)
    ax.set_title(
        "PEAD short (market-neutral) — BULL-CONDITIONAL: hedged mean return by regime "
        f"(full-sample Sharpe {d['overall']['net_sharpe']:.2f})"
    )
    ax.set_ylabel("mean hedged daily return (bps/day)")
    _finish(
        fig,
        ax,
        "pead_short_regime_robustness.json",
        os.path.join(FIGURES, "06_pead_short_regime_buckets.png"),
    )


def main() -> None:
    os.makedirs(FIGURES, exist_ok=True)
    fig_pairs()
    fig_statarb()
    fig_long_capped_vs_diversified()
    fig_long_hedged_collapse()
    fig_short_borrow_sweep()
    fig_short_regime_buckets()
    print(f"\nWrote {len(os.listdir(FIGURES))} files to docs/figures/")


if __name__ == "__main__":
    sys.exit(main())
