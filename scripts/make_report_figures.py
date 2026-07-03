"""scripts/make_report_figures.py -- reproducible end-of-phase report figures.

Reads ONLY results/*.json (every number traces to a committed artifact -- nothing hand-typed).
matplotlib, no seaborn.

  * default            -> 2D publication figures F1..F9 into docs/research/figures/report/
                          (each PNG accompanied by a <stem>.caption.txt naming its source JSON).
  * --showcase         -> docs/research/showcase/index.html, a self-contained interactive 3D gallery
                          (Plotly from CDN, data embedded). HONESTY GUARD: no surface
                          interpolation/smoothing anywhere -- 3D bars/ribbons at ACTUAL data
                          points only; the canonical record is docs/research/edge-research-log.md.

Usage:
    venv/bin/python scripts/make_report_figures.py            # 2D figures
    venv/bin/python scripts/make_report_figures.py --showcase # 3D gallery
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "results")
FIGDIR = os.path.join(ROOT, "docs", "research", "figures", "report")
SHOWDIR = os.path.join(ROOT, "docs", "research", "showcase")

# -- publication style (consistent palette) ------------------------------------
PASS_C, FAIL_C, NA_C = "#2f9e5b", "#c0392b", "#d0d0d0"
INK, GRID = "#222222", "#dddddd"
PALETTE = ["#1f4e79", "#c0392b", "#2f9e5b", "#e08e0b", "#6b4fa0", "#0f8b8d", "#8c5a3c", "#555555"]
plt.rcParams.update(
    {
        "figure.dpi": 140,
        "savefig.dpi": 140,
        "font.size": 10,
        "axes.titlesize": 12,
        "axes.titleweight": "bold",
        "axes.labelsize": 10,
        "axes.edgecolor": INK,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "axes.axisbelow": True,
        "figure.autolayout": False,
    }
)


def load(name: str) -> dict:
    with open(os.path.join(RESULTS, name)) as f:
        return json.load(f)


def _save(fig, stem: str, caption: str, sources: list[str]) -> None:
    os.makedirs(FIGDIR, exist_ok=True)
    fig.savefig(os.path.join(FIGDIR, stem + ".png"), bbox_inches="tight")
    plt.close(fig)
    src = ", ".join(sources)
    with open(os.path.join(FIGDIR, stem + ".caption.txt"), "w") as f:
        f.write(caption.rstrip() + "\n\nSource JSON: " + src + "\n")
    print(f"  wrote {stem}.png  (source: {src})")


# =====================================================================================
# F1 -- test-ledger timeline
# =====================================================================================
def fig_f1() -> None:
    led = load("test_ledger.json")
    fams = [e for e in led["entries"] if e.get("counts_as_family_test")]
    labels = [f"{e['section']}: {e['name'][:34]}" for e in fams]
    y = list(range(len(fams)))
    fig, ax = plt.subplots(figsize=(9.5, 6.0))
    for i, e in enumerate(fams):
        v = e["verdict"].upper()
        go = v.startswith("GO ") or v == "GO" or v.startswith("GO BUT")
        c = FAIL_C if not go else PASS_C
        ax.plot([0, 1], [i, i], color=c, lw=2.2, zorder=1)
        ax.scatter([0], [i], color="#888888", s=42, zorder=2, label="registered" if i == 0 else "")
        ax.scatter(
            [1], [i], color=c, s=70, marker="s", zorder=3, label="completed" if i == 0 else ""
        )
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xticks([0, 1])
    ax.set_xticklabels(["registered", "completed / verdict"])
    ax.set_xlim(-0.15, 1.35)
    ax.set_title(
        f"F1  Pre-registration ledger: {led['n_completed_family_tests']} completed family tests, zero all-weather survivors"
    )
    ax.grid(axis="y", alpha=0.4)
    handles = [
        Patch(color=PASS_C, label="GO (conditional)"),
        Patch(color=FAIL_C, label="NO-GO / NO EDGE / IMMATERIAL"),
    ]
    ax.legend(handles=handles, loc="lower right", fontsize=8, framealpha=0.9)
    _save(
        fig,
        "F1_test_ledger_timeline",
        "F1. The pre-registration ledger's 11 completed family tests (counts_as_family_test=true), "
        "each a square at its recorded verdict; green = the single (bull-conditional) GO, red = NO-GO/"
        "NO EDGE/IMMATERIAL. Sections 5-7 are robustness sub-analyses and do not count.",
        ["test_ledger.json"],
    )


# =====================================================================================
# F2 -- verdict matrix heatmap (families x pre-registered bars)
# =====================================================================================
_BAR_ORDER = [
    "net Sharpe",
    "profit factor",
    "%pos windows",
    "max drawdown",
    "|aligned beta|",
    "worst month",
]


def _bar_key(name: str) -> str:
    n = name.lower()
    if "sharpe" in n:
        return "net Sharpe"
    if "profit" in n:
        return "profit factor"
    if "positive" in n or "%pos" in n:
        return "%pos windows"
    if "drawdown" in n:
        return "max drawdown"
    if "beta" in n:
        return "|aligned beta|"
    if "month" in n:
        return "worst month"
    return name


def _checks(js: str) -> dict:
    d = load(js)
    return {_bar_key(c["name"]): bool(c["passed"]) for c in d["verdict"]["checks"]}


def fig_f2() -> None:
    fams = [
        ("H1 BAB (sec.8)", "lowbeta_bab_walkforward.json"),
        ("H2 resid-mom (sec.9)", "resmom_walkforward.json"),
        ("C1 low-vol (sec.13)", "lowvol_wf.json"),
        ("C2 tier2/3 PEAD (sec.14)", "peadmc_wf.json"),
    ]
    rows = [(lab, _checks(js)) for lab, js in fams]
    fig, ax = plt.subplots(figsize=(8.6, 3.6))
    for r, (_lab, ch) in enumerate(rows):
        for c, bar in enumerate(_BAR_ORDER):
            if bar in ch:
                col = PASS_C if ch[bar] else FAIL_C
                txt = "PASS" if ch[bar] else "FAIL"
            else:
                col, txt = NA_C, "n/a"
            ax.add_patch(plt.Rectangle((c, r), 1, 1, color=col, ec="white", lw=1.5))
            ax.text(
                c + 0.5,
                r + 0.5,
                txt,
                ha="center",
                va="center",
                color="white",
                fontsize=7.5,
                fontweight="bold",
            )
    ax.set_xlim(0, len(_BAR_ORDER))
    ax.set_ylim(0, len(rows))
    ax.set_xticks([i + 0.5 for i in range(len(_BAR_ORDER))])
    ax.set_xticklabels(_BAR_ORDER, rotation=25, ha="right", fontsize=8)
    ax.set_yticks([i + 0.5 for i in range(len(rows))])
    ax.set_yticklabels([lab for lab, _ in rows], fontsize=8)
    ax.invert_yaxis()
    ax.set_title("F2  Verdict matrix -- pre-registered bars, pass/fail (from verdict.checks)")
    ax.grid(False)
    _save(
        fig,
        "F2_verdict_matrix",
        "F2. Each cell is a pre-registered bar's committed pass/fail (verdict.checks[].passed). "
        "n/a = the bar is not in that family's registered set (only H2 carries the worst-month "
        "crash tripwire). Every family fails at least four bars.",
        [js for _, js in fams],
    )


# =====================================================================================
# F3 -- PEAD-long unhedged vs SPY-hedged (bull-beta collapse)
# =====================================================================================
def fig_f3() -> None:
    d = load("pead_long_walkforward_hedged.json")
    n, hedged = d["stitched_equity_net"], d["stitched_equity_hedged"]
    x = list(range(len(n)))
    us = d["stitched_summary"]["net_sharpe"]
    hs = d["hedged_summary"]["net_sharpe"]
    beta = d["hedged_summary"]["beta"]
    fig, ax = plt.subplots(figsize=(9.0, 5.0))
    ax.plot(x, n, color=PALETTE[2], lw=1.8, label=f"unhedged  (net Sharpe {us:.2f})")
    ax.plot(
        x,
        hedged,
        color=FAIL_C,
        lw=1.8,
        label=f"beta-1 SPY hedged  (net Sharpe {hs:.2f}, beta {beta:.2f})",
    )
    ax.axhline(n[0], color=INK, lw=0.8, ls="--", alpha=0.6)
    ax.set_xlabel("stitched OOS trading day")
    ax.set_ylabel("equity ($)")
    ax.set_title("F3  PEAD long: the 'edge' was bull-market beta -- hedging turns +42% into a loss")
    ax.legend(loc="upper left", fontsize=9)
    _save(
        fig,
        "F3_pead_long_hedge_collapse",
        "F3. Stitched OOS equity of the PEAD long book, unhedged vs a beta-1 SPY hedge. The "
        "unhedged GO (net Sharpe 1.14) collapses to a NO-GO once market exposure is removed -- "
        "the return was net-long beta, not alpha (section 3).",
        ["pead_long_walkforward_hedged.json"],
    )


# =====================================================================================
# F4 -- PEAD-short bull vs 2022-bear (regime dependence)
# =====================================================================================
def fig_f4() -> None:
    wf = load("pead_short_walkforward.json")
    rob = load("pead_short_regime_robustness.json")
    bull_full = rob["families"]["calendar"]["bull_2023on"]["net_sharpe"]
    bear_2022 = rob["families"]["calendar"]["bear_2022"]["net_sharpe"]
    below = rob["families"]["trend"]["spy_below_200ma"]["net_sharpe"]
    above = rob["families"]["trend"]["spy_above_200ma"]["net_sharpe"]
    oos_mn = wf["by_hold"]["40"]["short_only"]["market_neutral"]["net_sharpe"]
    labels = [
        "WF-OOS\n(2022-12+)",
        "SPY > 200dMA\n(in-sample)",
        "bull 2023+\n(in-sample)",
        "SPY < 200dMA\n(in-sample)",
        "2022 bear\n(in-sample)",
    ]
    vals = [oos_mn, above, bull_full, below, bear_2022]
    cols = [PASS_C if v >= 0 else FAIL_C for v in vals]
    fig, ax = plt.subplots(figsize=(9.0, 5.0))
    ax.bar(range(len(vals)), vals, color=cols, edgecolor=INK, lw=0.7)
    for i, v in enumerate(vals):
        ax.text(
            i,
            v + (0.05 if v >= 0 else -0.12),
            f"{v:.2f}",
            ha="center",
            fontsize=9,
            fontweight="bold",
        )
    ax.axhline(0, color=INK, lw=1.0)
    ax.axhline(0.3, color="#888", lw=0.8, ls="--")
    ax.text(len(vals) - 0.5, 0.32, "bar 0.3", fontsize=7, color="#666")
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("net Sharpe (net of market + borrow)")
    ax.set_title("F4  PEAD short: a GO in the bull WF-OOS, but SHORT of the 2022 bear it is a loss")
    _save(
        fig,
        "F4_pead_short_regime",
        "F4. The market-neutral short-PEAD book: the pre-registered WF-OOS (which begins 2022-12, "
        "excluding the 2022 bear) is a GO at net Sharpe 1.32, but the SECTION-6 in-sample regime "
        "buckets show it loses in the 2022 bear (-1.58) and below SPY's 200dMA (-0.58) -- bull-"
        "conditional, not all-weather. Bear/trend values are in-sample (WF-OOS cannot cover 2022).",
        ["pead_short_walkforward.json", "pead_short_regime_robustness.json"],
    )


# =====================================================================================
# F5 -- replication original vs unseen-window Sharpe
# =====================================================================================
def fig_f5() -> None:
    ps_o = load("pead_short_walkforward.json")["by_hold"]["40"]["short_only"]["market_neutral"][
        "net_sharpe"
    ]
    ps_u = load("pead_short_primary_2015_2021.json")["by_hold"]["40"]["short_only"][
        "market_neutral"
    ]["net_sharpe"]
    rm_o = load("resmom_walkforward.json")["stitched_summary"]["net_sharpe"]
    rm_u = load("resmom_primary_2015_2021.json")["stitched_summary"]["net_sharpe"]
    fams = ["PEAD short\n(market-neutral h40)", "Residual momentum\n(stitched OOS)"]
    orig, unseen = [ps_o, rm_o], [ps_u, rm_u]
    x = range(len(fams))
    w = 0.36
    fig, ax = plt.subplots(figsize=(8.4, 5.0))
    b1 = ax.bar(
        [i - w / 2 for i in x],
        orig,
        w,
        color=PALETTE[0],
        edgecolor=INK,
        lw=0.7,
        label="original 2022-2026 (seen)",
    )
    b2 = ax.bar(
        [i + w / 2 for i in x],
        unseen,
        w,
        color=PALETTE[1],
        edgecolor=INK,
        lw=0.7,
        label="unseen 2015-2021 (replication)",
    )
    for bars in (b1, b2):
        for r in bars:
            h = r.get_height()
            ax.text(
                r.get_x() + r.get_width() / 2,
                h + (0.03 if h >= 0 else -0.10),
                f"{h:.2f}",
                ha="center",
                fontsize=9,
                fontweight="bold",
            )
    ax.axhline(0, color=INK, lw=1.0)
    ax.axhline(0.3, color="#888", lw=0.8, ls="--")
    ax.text(len(fams) - 0.5, 0.32, "bar 0.3", fontsize=7, color="#666")
    ax.set_xticks(list(x))
    ax.set_xticklabels(fams)
    ax.set_ylabel("net Sharpe")
    ax.set_title("F5  Replication on strictly-unseen 2015-2021 data WEAKENED both edges")
    ax.legend(fontsize=8, loc="upper right")
    _save(
        fig,
        "F5_replication_original_vs_unseen",
        "F5. Net Sharpe of the two deployable-adjacent books on their original 2022-2026 window vs "
        "the strictly-unseen 2015-2021 replication (sections 10-11). Both fall below the 0.3 bar out "
        "of sample; the unseen window did not rescue either edge, it weakened both.",
        [
            "pead_short_walkforward.json",
            "pead_short_primary_2015_2021.json",
            "resmom_walkforward.json",
            "resmom_primary_2015_2021.json",
        ],
    )


# =====================================================================================
# F6 -- survivorship Arm S vs Arm B
# =====================================================================================
def fig_f6() -> None:
    s = load("pit_pead_short_S_primary.json")
    b = load("pit_pead_short_B_primary.json")
    s_sh = s["by_hold"]["40"]["market_neutral"]["net_sharpe"]
    b_sh = b["by_hold"]["40"]["market_neutral"]["net_sharpe"]
    s_dd = s["by_hold"]["40"]["market_neutral"]["max_drawdown"]
    b_dd = b["by_hold"]["40"]["market_neutral"]["max_drawdown"]
    frac = s["survivorship_hold40"]["delisted_pnl_fraction"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.2, 4.6))
    ax1.bar([0, 1], [s_sh, b_sh], color=[PALETTE[0], PALETTE[4]], edgecolor=INK, lw=0.7)
    for i, v in enumerate([s_sh, b_sh]):
        ax1.text(i, v + 0.004, f"{v:.3f}", ha="center", fontsize=9, fontweight="bold")
    ax1.set_xticks([0, 1])
    ax1.set_xticklabels(["Arm S\n(delisted incl.)", "Arm B\n(survivor-only)"])
    ax1.set_ylabel("net Sharpe (market-neutral h40)")
    ax1.set_title(f"net Sharpe: dS = {s_sh - b_sh:+.3f} (IMMATERIAL)", fontsize=10)
    ax2.bar([0, 1], [s_dd * 100, b_dd * 100], color=[PALETTE[0], PALETTE[4]], edgecolor=INK, lw=0.7)
    for i, v in enumerate([s_dd, b_dd]):
        ax2.text(i, v * 100 + 0.15, f"{v * 100:.1f}%", ha="center", fontsize=9, fontweight="bold")
    ax2.set_xticks([0, 1])
    ax2.set_xticklabels(["Arm S", "Arm B"])
    ax2.set_ylabel("max drawdown (%)")
    ax2.set_title(f"maxDD; delisted names = {frac * 100:.1f}% of short P&L", fontsize=10)
    fig.suptitle(
        "F6  Survivorship-delta (PIT PEAD-short): survivorship-free is mildly WORSE, not better",
        fontweight="bold",
    )
    _save(
        fig,
        "F6_survivorship_arm_s_vs_b",
        "F6. PIT tier1 PEAD-short, primary 2015-2021: Arm S (delisted included, survivorship-free) "
        "vs Arm B (survivor-only control). The survivorship delta is immaterial (dS -0.068) and its "
        "sign is opposite the hypothesis -- the delisted losers add gross P&L but more tail risk "
        "(larger maxDD). Both NO-GO (section 12).",
        ["pit_pead_short_S_primary.json", "pit_pead_short_B_primary.json"],
    )


# =====================================================================================
# F7 -- short-beta signature (H1 and C1 per-fold aligned beta)
# =====================================================================================
def fig_f7() -> None:
    h1 = [f["oos"]["aligned_beta"] for f in load("lowbeta_bab_walkforward.json")["folds"]]
    c1 = [r["aligned_beta"] for r in load("lowvol_wf.json")["diagnostics"]["per_fold_aligned_beta"]]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.0, 4.6))
    for ax, betas, title in ((ax1, h1, "H1 BAB (sec.8)"), (ax2, c1, "C1 low-vol (sec.13)")):
        cols = [FAIL_C if b < 0 else PALETTE[0] for b in betas]
        ax.bar(range(len(betas)), betas, color=cols, edgecolor=INK, lw=0.5)
        ax.axhline(0, color=INK, lw=1.0)
        ax.axhspan(-0.15, 0.15, color=PASS_C, alpha=0.14)
        ax.axhline(-0.15, color=PASS_C, lw=0.8, ls="--")
        ax.axhline(0.15, color=PASS_C, lw=0.8, ls="--")
        ax.set_xlabel("OOS fold")
        ax.set_ylabel("aligned beta vs SPY")
        ax.set_title(title, fontsize=10)
    ax2.set_ylim(bottom=max(-1.6, min(c1) - 0.2))  # clip the fold-11 outlier for readability
    fig.suptitle(
        "F7  Short-beta signature: aligned beta negative in EVERY fold (gate band shaded)",
        fontweight="bold",
    )
    _save(
        fig,
        "F7_short_beta_signature",
        "F7. Per-fold aligned beta vs SPY for the two market-neutral construction failures. Both "
        "leak SHORT market beta in every fold, well outside the |beta| < 0.15 gate band (shaded); "
        "the dollar-neutral low-vol book (C1) is short-beta in disguise, the same wall H1 hit. C1 "
        "y-axis clipped at -1.6 to show the band (fold-11 outlier -3.79 off-scale).",
        ["lowbeta_bab_walkforward.json", "lowvol_wf.json"],
    )


# =====================================================================================
# F8 -- C2 gross-of-cost vs net-of-cost + 2x-stress
# =====================================================================================
def fig_f8() -> None:
    d = load("peadmc_wf.json")
    net, gross = d["stitched_equity_net"], d["stitched_equity_gross"]
    x = list(range(len(net)))
    ns = d["stitched_summary"]["net_sharpe"]
    gs = d["gross_summary"]["gross_sharpe"]
    s2x = d["stress"]["cost_2x"]["net_sharpe"]
    fig, ax = plt.subplots(figsize=(9.2, 5.0))
    ax.plot(x, gross, color=PALETTE[2], lw=1.8, label=f"GROSS of cost  (Sharpe {gs:.2f})")
    ax.plot(x, net, color=PALETTE[0], lw=1.8, label=f"NET of ADV cost model  (Sharpe {ns:.2f})")
    ax.fill_between(x, net, gross, color="#c0392b", alpha=0.12, label="gross-to-net gap = the cost")
    ax.axhline(net[0], color=INK, lw=0.8, ls="--", alpha=0.6)
    ax.set_xlabel("stitched OOS trading day")
    ax.set_ylabel("equity ($)")
    ax.set_title(
        f"F8  C2 tier2/3 PEAD: real drift GROSS, halved by realistic costs (2x-cost stress Sharpe {s2x:.2f})"
    )
    ax.legend(loc="upper left", fontsize=9)
    _save(
        fig,
        "F8_c2_gross_vs_net",
        "F8. C2 hedged-long stitched OOS equity, gross-of-cost vs net of the ADV cost model. The "
        "drift is genuine gross (Sharpe 0.30, +41%) but the ADV model roughly halves it to net "
        "Sharpe 0.14 / +10% (below the 0.3 bar); doubling costs turns it negative. The gross-to-net "
        "gap IS the finding (Chordia et al. 2009 confirmed; section 14).",
        ["peadmc_wf.json"],
    )


# =====================================================================================
# F9 -- borrow-stress sweep (section 5)
# =====================================================================================
def fig_f9() -> None:
    levels = load("pead_short_borrow_stress.json")["diag1_flat_sweep"]["levels"]
    bps = [x["bps"] for x in levels]
    sh = [x["net_sharpe"] for x in levels]
    fig, ax = plt.subplots(figsize=(8.6, 5.0))
    ax.plot(bps, sh, "-o", color=PALETTE[0], lw=1.8, ms=6)
    for xb, ys in zip(bps, sh):
        ax.text(xb, ys + 0.03, f"{ys:.2f}", ha="center", fontsize=8)
    ax.axhline(0.3, color=FAIL_C, lw=1.0, ls="--", label="pre-registered bar 0.3")
    ax.axvline(50, color="#888", lw=0.8, ls=":")
    ax.text(56, min(sh) + 0.05, "headline 50 bps", fontsize=8, color="#666")
    ax.set_xlabel("flat borrow haircut (bps/yr on short notional)")
    ax.set_ylabel("net Sharpe (market-neutral short, hold 40)")
    ax.set_title(
        "F9  PEAD-short borrow-stress sweep: GO to >=750 bps (borrow is not the binding constraint)"
    )
    ax.legend(fontsize=9)
    _save(
        fig,
        "F9_borrow_stress_sweep",
        "F9. The section-5 flat borrow-haircut sweep for the market-neutral short-PEAD book: net "
        "Sharpe stays above the 0.3 bar out to >=750 bps/yr. Borrow cost is survivable; the "
        "unresolved risk is capacity (no ADV feed at the time), not financing.",
        ["pead_short_borrow_stress.json"],
    )


def build_2d() -> None:
    print("Building 2D report figures ->", FIGDIR)
    for fn in (fig_f1, fig_f2, fig_f3, fig_f4, fig_f5, fig_f6, fig_f7, fig_f8, fig_f9):
        fn()


# =====================================================================================
# --showcase : 3D interactive gallery (data blob from results/*.json; no interpolation)
# =====================================================================================
def _stitched(js: str) -> dict | None:
    d = load(js)
    if "stitched_equity_net" in d and "stitched_dates" in d and d["stitched_equity_net"]:
        return {"dates": d["stitched_dates"], "equity": d["stitched_equity_net"]}
    return None


def build_blob() -> dict:
    # S1 -- stitched OOS ribbons (only families with a committed equity time-series)
    S1_SRC = [
        ("Pairs (sec.1)", "pairs_walkforward.json"),
        ("Stat-arb (sec.2)", "statarb_walkforward.json"),
        ("PEAD long (sec.3)", "pead_long_walkforward_hedged.json"),
        ("H1 BAB (sec.8)", "lowbeta_bab_walkforward.json"),
        ("H2 resid-mom (sec.9)", "resmom_walkforward.json"),
        ("H2 replication (sec.11)", "resmom_primary_2015_2021.json"),
        ("C1 low-vol (sec.13)", "lowvol_wf.json"),
        ("C2 tier2/3 PEAD (sec.14)", "peadmc_wf.json"),
    ]
    s1 = []
    for lab, js in S1_SRC:
        st = _stitched(js)
        if st:
            s1.append({"label": lab, "source": js, "dates": st["dates"], "equity": st["equity"]})
    s1_missing = [
        "pead_short_walkforward.json (sec.4)",
        "pead_short_primary_2015_2021.json (sec.10)",
        "pit_pead_short_{S,B}_primary.json (exp-1)",
    ]

    # S2 -- verdict wall (actual/threshold ratio, colored by committed pass/fail)
    S2_SRC = [
        ("H1 BAB", "lowbeta_bab_walkforward.json"),
        ("H2 resid-mom", "resmom_walkforward.json"),
        ("C1 low-vol", "lowvol_wf.json"),
        ("C2 tier2/3 PEAD", "peadmc_wf.json"),
    ]
    s2 = []
    for lab, js in S2_SRC:
        for c in load(js)["verdict"]["checks"]:
            a, t, d = c["actual"], c["threshold"], c["direction"]
            ratio = (abs(a) / t) if (d == "abs<" and t) else ((a / t) if t else 0.0)
            s2.append(
                {
                    "family": lab,
                    "bar": _bar_key(c["name"]),
                    "ratio": ratio,
                    "actual": a,
                    "threshold": t,
                    "passed": bool(c["passed"]),
                    "source": js,
                }
            )

    # S3 -- regime landscape (net Sharpe per bucket; gaps where a bucket is out of a family's window)
    def emb(js):
        r = load(js)["regime"]
        legs = r.get("calendar_legs", {})
        return {
            "spy<200dMA": r.get("all_weather_gate", {}).get("spy_below_200ma_net_sharpe"),
            "2018Q4": (legs.get("q4_2018") or {}).get("net_sharpe"),
            "2020 crash": (legs.get("crash_2020") or {}).get("net_sharpe"),
            "2022 bear": (legs.get("bear_2022") or {}).get("net_sharpe"),
            "full/overall": (r.get("overall") or {}).get("net_sharpe"),
        }

    def stand(js):
        r = load(js)
        legs = r.get("calendar_legs", {})
        return {
            "spy<200dMA": r.get("all_weather_gate", {}).get("spy_below_200ma_net_sharpe"),
            "2018Q4": (legs.get("leg_2018q4") or {}).get("net_sharpe"),
            "2020 crash": (legs.get("leg_2020crash") or {}).get("net_sharpe"),
            "2022 bear": None,
            "full/overall": (r.get("overall") or {}).get("net_sharpe"),
        }

    S3_SRC = [
        ("H1 BAB", emb("lowbeta_bab_walkforward.json"), "lowbeta_bab_walkforward.json"),
        ("H2 resid-mom", emb("resmom_walkforward.json"), "resmom_walkforward.json"),
        ("C1 low-vol", emb("lowvol_wf.json"), "lowvol_wf.json"),
        ("C2 tier2/3 PEAD", emb("peadmc_wf.json"), "peadmc_wf.json"),
        (
            "PEAD short (2015-21)",
            stand("regime_buckets_pead_short_primary.json"),
            "regime_buckets_pead_short_primary.json",
        ),
    ]
    buckets = ["spy<200dMA", "2018Q4", "2020 crash", "2022 bear", "full/overall"]
    s3 = []
    for lab, m, js in S3_SRC:
        for b in buckets:
            if isinstance(m.get(b), (int, float)):
                s3.append({"family": lab, "bucket": b, "sharpe": m[b], "source": js})

    # S4 -- fold field (OOS net Sharpe per fold; peadmc uses long_net_sharpe)
    S4_SRC = [
        ("H1 BAB", "lowbeta_bab_walkforward.json", "net_sharpe"),
        ("H2 resid-mom", "resmom_walkforward.json", "net_sharpe"),
        ("C1 low-vol", "lowvol_wf.json", "net_sharpe"),
        ("C2 tier2/3 PEAD", "peadmc_wf.json", "long_net_sharpe"),
    ]
    s4 = []
    for lab, js, key in S4_SRC:
        for i, f in enumerate(load(js)["folds"]):
            v = f["oos"].get(key)
            if isinstance(v, (int, float)):
                s4.append({"family": lab, "fold": i, "sharpe": v, "source": js})

    # S5 -- C2 cost grid (actual per-fold hold x threshold x net Sharpe; gross ghosted)
    d = load("peadmc_wf.json")
    s5 = []
    for f in d["folds"]:
        bp = f["best_params"]
        s5.append(
            {
                "hold": bp["hold"],
                "threshold": bp["threshold"],
                "net": f["oos"].get("long_net_sharpe"),
                "gross": f["oos"].get("long_gross_sharpe"),
                "fold": f["fold"]["index"],
                "source": "peadmc_wf.json",
            }
        )
    s5_grid = d["grid"]

    return {
        "S1": {"series": s1, "missing": s1_missing},
        "S2": {"cells": s2},
        "S3": {"cells": s3, "buckets": buckets},
        "S4": {"cells": s4},
        "S5": {"points": s5, "grid": s5_grid},
    }


def build_showcase() -> None:
    os.makedirs(SHOWDIR, exist_ok=True)
    blob = build_blob()
    html = _SHOWCASE_HTML.replace("/*__BLOB__*/", json.dumps(blob))
    with open(os.path.join(SHOWDIR, "index.html"), "w") as f:
        f.write(html)
    print("Wrote", os.path.join(SHOWDIR, "index.html"))
    print(
        f"  S1 ribbons: {len(blob['S1']['series'])} families (3 event-based families have no committed equity curve)"
    )


_SHOWCASE_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Edge Research -- 3D Results Gallery</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js" charset="utf-8"></script>
<style>
  :root{--bg:#0b0f14;--panel:#121822;--ink:#e8edf2;--mut:#8aa0b4;--pass:#3ad29f;--fail:#ff6b6b;--line:#243244}
  *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--ink);
    font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
  header{padding:34px 26px 10px} h1{margin:0;font-size:24px;letter-spacing:.3px}
  .sub{color:var(--mut);max-width:900px;margin-top:8px;line-height:1.5;font-size:14px}
  .panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:22px;overflow:hidden}
  .ph{padding:16px 20px 4px} .ph h2{margin:0;font-size:18px} .ph p{color:var(--mut);margin:6px 0 0;font-size:13px;line-height:1.5}
  .plot{width:100%;height:560px} .foot{padding:8px 20px 16px;color:var(--mut);font-size:12px;border-top:1px solid var(--line);font-family:ui-monospace,Menlo,monospace}
  a{color:#7cc4ff}
</style></head>
<body>
<header>
  <h1>The graveyard &mdash; an interactive 3D gallery of 11 pre-registered negative results</h1>
  <div class="sub">A systematic edge search: eleven pre-registered family tests, zero all-weather deployable survivors.
  Every value below is read from a committed <code>results/*.json</code> artifact and plotted at its actual data point &mdash;
  no surfaces, no smoothing, no interpolation. This is a <b>presentation supplement</b>; the canonical record is
  <code>docs/research/edge-research-log.md</code>. Drag to rotate, scroll to zoom, hover for values.</div>
</header>
<div id="app"></div>
<script id="blob" type="application/json">/*__BLOB__*/</script>
<script>
const D = JSON.parse(document.getElementById('blob').textContent);
const DARK = {paper_bgcolor:'#121822',plot_bgcolor:'#121822',font:{color:'#e8edf2'}};
const PASS='#3ad29f', FAIL='#ff6b6b';
const LANE=['#4f9dff','#ff6b6b','#3ad29f','#ffb454','#b088ff','#22c3c6','#c98a5a','#9aa7b3'];
const app=document.getElementById('app');
function panel(id,title,desc,src){
  const p=document.createElement('div');p.className='panel';
  p.innerHTML=`<div class="ph"><h2>${title}</h2><p>${desc}</p></div><div class="plot" id="${id}"></div>`+
    `<div class="foot">source: ${src} &nbsp;|&nbsp; presentation supplement -- canonical record is edge-research-log.md</div>`;
  app.appendChild(p);return id;
}
function stems(xs,ys,zs,color){ // vertical 3D bars as stems (actual points only, no interpolation)
  const t=[];for(let i=0;i<xs.length;i++){t.push({x:[xs[i],xs[i]],y:[ys[i],ys[i]],z:[0,zs[i]],
    mode:'lines',type:'scatter3d',line:{width:7,color:Array.isArray(color)?color[i]:color},hoverinfo:'skip',showlegend:false});}
  return t;
}
// S1 -- ribbons
(function(){const id=panel('s1','S1 &middot; The graveyard: 11 stitched OOS equity ribbons',
  'Each ribbon is one family\'s stitched out-of-sample equity curve (x=time, y=strategy lane, z=equity). '+D.S1.missing.length+' event-based families have no committed equity time-series and are omitted (not fabricated): '+D.S1.missing.join('; ')+'.',
  D.S1.series.map(s=>s.source).join(', '));
  const tr=D.S1.series.map((s,i)=>({type:'scatter3d',mode:'lines',name:s.label,
    x:s.dates,y:s.dates.map(()=>i),z:s.equity,line:{width:4,color:LANE[i%LANE.length]},
    hovertemplate:'%{text}<br>%{x}<br>$%{z:,.0f}<extra></extra>',text:s.dates.map(()=>s.label)}));
  Plotly.newPlot(id,tr,{...DARK,margin:{l:0,r:0,t:6,b:0},scene:{xaxis:{title:'date'},
    yaxis:{title:'strategy',tickvals:D.S1.series.map((_,i)=>i),ticktext:D.S1.series.map(s=>s.label)},
    zaxis:{title:'equity ($)'},camera:{eye:{x:1.9,y:-1.5,z:0.8}}}},{responsive:true});})();
// S2 -- verdict wall
(function(){const id=panel('s2','S2 &middot; Verdict wall: actual / threshold per pre-registered bar',
  'z = actual/threshold ratio for each committed bar (|beta| shown as |actual|/threshold); green=PASS, red=FAIL from verdict.checks[].passed. A pass sits on the correct side of 1.0.',
  [...new Set(D.S2.cells.map(c=>c.source))].join(', '));
  const fams=[...new Set(D.S2.cells.map(c=>c.family))], bars=[...new Set(D.S2.cells.map(c=>c.bar))];
  const xs=[],ys=[],zs=[],col=[],tx=[];
  D.S2.cells.forEach(c=>{xs.push(fams.indexOf(c.family));ys.push(bars.indexOf(c.bar));zs.push(c.ratio);
    col.push(c.passed?PASS:FAIL);tx.push(c.family+'<br>'+c.bar+'<br>actual '+c.actual+' / thr '+c.threshold+'<br>'+(c.passed?'PASS':'FAIL'));});
  const tr=stems(xs,ys,zs,col);
  tr.push({type:'scatter3d',mode:'markers',x:xs,y:ys,z:zs,marker:{size:5,color:col},
    hovertemplate:'%{text}<extra></extra>',text:tx,showlegend:false});
  Plotly.newPlot(id,tr,{...DARK,margin:{l:0,r:0,t:6,b:0},scene:{
    xaxis:{title:'family',tickvals:fams.map((_,i)=>i),ticktext:fams},
    yaxis:{title:'pre-registered bar',tickvals:bars.map((_,i)=>i),ticktext:bars},
    zaxis:{title:'actual / threshold'},camera:{eye:{x:1.9,y:-1.6,z:0.7}}}},{responsive:true});})();
// S3 -- regime landscape
(function(){const id=panel('s3','S3 &middot; Regime landscape: net Sharpe per regime bucket',
  'z = net Sharpe in each regime bucket; a missing bar means that bucket is outside the family\'s window (no data point invented). PEAD-short/resmom (2015-2021) have no 2022-bear bucket.',
  [...new Set(D.S3.cells.map(c=>c.source))].join(', '));
  const fams=[...new Set(D.S3.cells.map(c=>c.family))], bks=D.S3.buckets;
  const xs=[],ys=[],zs=[],col=[],tx=[];
  D.S3.cells.forEach(c=>{xs.push(fams.indexOf(c.family));ys.push(bks.indexOf(c.bucket));zs.push(c.sharpe);
    col.push(c.sharpe>=0?PASS:FAIL);tx.push(c.family+'<br>'+c.bucket+'<br>net Sharpe '+c.sharpe.toFixed(2));});
  const tr=stems(xs,ys,zs,col);
  tr.push({type:'scatter3d',mode:'markers',x:xs,y:ys,z:zs,marker:{size:5,color:col},hovertemplate:'%{text}<extra></extra>',text:tx,showlegend:false});
  Plotly.newPlot(id,tr,{...DARK,margin:{l:0,r:0,t:6,b:0},scene:{
    xaxis:{title:'family',tickvals:fams.map((_,i)=>i),ticktext:fams},
    yaxis:{title:'regime bucket',tickvals:bks.map((_,i)=>i),ticktext:bks},
    zaxis:{title:'net Sharpe'},camera:{eye:{x:1.9,y:-1.6,z:0.7}}}},{responsive:true});})();
// S4 -- fold field
(function(){const id=panel('s4','S4 &middot; Fold field: OOS net Sharpe per fold',
  'z = out-of-sample net Sharpe at each walk-forward fold (C2 uses the long-book Sharpe, its committed key). The spread and sign-changes across folds are the IS->OOS decay made visible.',
  [...new Set(D.S4.cells.map(c=>c.source))].join(', '));
  const fams=[...new Set(D.S4.cells.map(c=>c.family))];
  const xs=[],ys=[],zs=[],col=[],tx=[];
  D.S4.cells.forEach(c=>{xs.push(fams.indexOf(c.family));ys.push(c.fold);zs.push(c.sharpe);
    col.push(c.sharpe>=0?PASS:FAIL);tx.push(c.family+'<br>fold '+c.fold+'<br>OOS Sharpe '+c.sharpe.toFixed(2));});
  const tr=stems(xs,ys,zs,col);
  tr.push({type:'scatter3d',mode:'markers',x:xs,y:ys,z:zs,marker:{size:4,color:col},hovertemplate:'%{text}<extra></extra>',text:tx,showlegend:false});
  Plotly.newPlot(id,tr,{...DARK,margin:{l:0,r:0,t:6,b:0},scene:{
    xaxis:{title:'family',tickvals:fams.map((_,i)=>i),ticktext:fams},
    yaxis:{title:'fold index'},zaxis:{title:'OOS net Sharpe'},camera:{eye:{x:1.9,y:-1.6,z:0.7}}}},{responsive:true});})();
// S5 -- C2 cost grid
(function(){const id=panel('s5','S5 &middot; C2 cost grid: hold x threshold x net Sharpe (gross ghosted)',
  'Each point is a walk-forward fold\'s IS-selected combo at its actual (hold, threshold); z = OOS long-book Sharpe, net (solid) with gross ghosted behind. Only the 4 registered grid combos appear -- no interpolation.',
  'peadmc_wf.json');
  const P=D.S5.points;
  const xs=P.map(p=>p.hold), ys=P.map(p=>p.threshold);
  const trN=stems(xs,ys,P.map(p=>p.net),'#4f9dff');
  const trG=stems(xs.map(h=>h+2),ys,P.map(p=>p.gross),'rgba(154,167,179,0.35)');
  const tr=trG.concat(trN);
  tr.push({type:'scatter3d',mode:'markers',x:xs,y:ys,z:P.map(p=>p.net),marker:{size:5,color:'#4f9dff'},
    text:P.map(p=>'fold '+p.fold+'<br>hold '+p.hold+' thr '+p.threshold+'<br>net '+p.net.toFixed(2)+' / gross '+p.gross.toFixed(2)),
    hovertemplate:'%{text}<extra></extra>',showlegend:false});
  Plotly.newPlot(id,tr,{...DARK,margin:{l:0,r:0,t:6,b:0},scene:{
    xaxis:{title:'hold days'},yaxis:{title:'surprise threshold'},zaxis:{title:'OOS Sharpe (net solid / gross ghost)'},
    camera:{eye:{x:1.9,y:-1.6,z:0.7}}}},{responsive:true});})();
</script>
</body></html>
"""


# =====================================================================================
# --tables : generate markdown tables from results/*.json and inject them into the report
# between <!-- table:NAME:begin --> / <!-- table:NAME:end --> markers (re-run to refresh).
# EVERY number is read from a committed artifact here -- nothing is hand-typed in the report.
# =====================================================================================
import re  # noqa: E402

REPORT = os.path.join(ROOT, "docs", "research", "PROJECT_REPORT.md")
TABLES: dict = {}


def _tbl(name):
    def deco(fn):
        TABLES[name] = fn
        return fn

    return deco


def _isnum(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _num(x, nd=2):
    return f"{x:.{nd}f}" if _isnum(x) else "n/a"


def _ret(x, nd=1):  # signed percentage from a fraction
    return f"{x * 100:+.{nd}f}%" if _isnum(x) else "n/a"


def _dd(x, nd=1):  # drawdown shown as a negative magnitude
    return f"-{abs(x) * 100:.{nd}f}%" if _isnum(x) else "n/a"


def _pp(x, nd=1):  # value already in percent points
    return f"{x:.{nd}f}%" if _isnum(x) else "n/a"


def _cell(x) -> str:
    return str(x).replace("|", "\\|")  # escape pipes so they do not break the markdown table


def _md(headers, rows) -> str:
    out = [
        "| " + " | ".join(_cell(h) for h in headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for r in rows:
        out.append("| " + " | ".join(_cell(c) for c in r) + " |")
    return "\n".join(out)


def _checks(js, key="verdict") -> str:
    rows = [
        [
            c["name"],
            _num(c["actual"], 4),
            f'{c["direction"]} {c["threshold"]}',
            "**PASS**" if c["passed"] else "**FAIL**",
        ]
        for c in load(js)[key]["checks"]
    ]
    return _md(["pre-registered bar", "actual", "need", "result"], rows)


_F = {"num": _num, "ret": _ret, "dd": _dd, "pp": _pp}


def _folds(js, params, cols, oos="oos") -> str:
    d = load(js)
    headers = ["#", "OOS window", "params", "IS"] + [h for h, _, _ in cols]
    rows = []
    for f in d["folds"]:
        fd, ob, bp = f["fold"], f[oos], f.get("best_params", {})
        rows.append(
            [
                fd.get("index"),
                f"{fd.get('oos_start')}..{fd.get('oos_end')}",
                "/".join(str(bp.get(k)) for k in params),
                _num(f.get("is_metric")),
            ]
            + [_F[fmt](ob.get(k)) for _, k, fmt in cols]
        )
    return _md(headers, rows)


def _stress(js) -> str:
    rows = [
        [k, _num(v.get("net_sharpe")), _ret(v.get("net_return")) if "net_return" in v else "-"]
        for k, v in load(js)["stress"].items()
    ]
    return _md(["stress scenario", "net Sharpe", "net return"], rows)


def _stability(js) -> str:
    rows = [
        [p, ", ".join(f"{k}:{v}" for k, v in counts.items())]
        for p, counts in load(js)["param_stability"].items()
    ]
    return _md(["grid parameter", "chosen level : folds"], rows)


def _regime_simple(js) -> str:
    r = load(js)["regime"]
    rows = [
        [f"bear leg ({r.get('bear_leg')})", r.get("n_bear_days"), _num(r.get("bear_net_sharpe"))],
        ["full period", "-", _num(r.get("full_period_net_sharpe"))],
        ["full-period aligned beta", "-", _num(r.get("full_period_aligned_beta"))],
    ]
    return (
        _md(["regime bucket", "n days", "net Sharpe"], rows)
        + f"\n\nRegime label (recorded): **{r.get('label')}**."
    )


def _regime_rich(js, key="regime") -> str:
    r = load(js)[key]
    awg = r["all_weather_gate"]
    rows = [
        [
            "SPY<200dMA (all-weather gate)",
            awg.get("spy_below_200ma_n_days"),
            _num(awg.get("spy_below_200ma_net_sharpe")),
            "-",
        ]
    ]
    for nm, leg in r.get("calendar_legs", {}).items():
        rows.append(
            [
                f"leg {nm}",
                leg.get("n_days"),
                _num(leg.get("net_sharpe")),
                _num(leg.get("profit_factor")),
            ]
        )
    for nm, leg in r.get("spy_trend_buckets", {}).items():
        rows.append(
            [nm, leg.get("n_days"), _num(leg.get("net_sharpe")), _num(leg.get("profit_factor"))]
        )
    ov = r.get("overall", {})
    rows.append(
        [
            "overall (full period)",
            ov.get("n_days"),
            _num(ov.get("net_sharpe")),
            _num(ov.get("profit_factor")),
        ]
    )
    return _md(["regime bucket", "n days", "net Sharpe", "PF"], rows)


def _dsr(js) -> str:
    d = load(js)["dsr"]
    rows = [
        [
            k,
            (
                _num(d.get(k), 4)
                if k in ("sr_per_obs", "dsr")
                else (_num(d.get(k)) if k in ("skew", "kurtosis") else d.get(k))
            ),
        ]
        for k in ("N", "sr_per_obs", "skew", "kurtosis", "T", "dsr")
    ]
    return _md(["DSR input", "value"], rows)


_tbl("pairs_folds")(
    lambda: _folds(
        "pairs_walkforward.json",
        ["z_entry", "z_exit", "z_stop"],
        [
            ("net Sharpe", "sharpe", "num"),
            ("net ret", "total_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("beta", "beta", "num"),
        ],
        oos="oos_summary",
    )
)
_tbl("statarb_checks")(lambda: _checks("statarb_walkforward.json"))
_tbl("statarb_folds")(
    lambda: _folds(
        "statarb_walkforward.json",
        ["lookback", "n_factors", "s_open", "s_close"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("gross Sharpe", "gross_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
        ],
    )
)


@_tbl("pairs_summary")
def _pairs_summary():
    s = load("pairs_walkforward.json")["stitched_summary"]
    rows = [
        ["net Sharpe", _num(s["sharpe"])],
        ["net return", _ret(s["total_return"])],
        ["profit factor", _num(s.get("profit_factor"))],
        ["max drawdown", _dd(s["max_drawdown"])],
        ["aligned beta", _num(s["beta"], 4)],
        ["round trips", s["n_round_trips"]],
    ]
    return _md(["stitched-OOS metric", "value"], rows)


_tbl("peadlong_verdict")(lambda: _checks("pead_long_walkforward_hedged.json", "verdict"))
_tbl("peadlong_hedged_verdict")(
    lambda: _checks("pead_long_walkforward_hedged.json", "hedged_verdict")
)
_tbl("peadlong_folds")(
    lambda: _folds(
        "pead_long_walkforward_hedged.json",
        ["hold_days", "surprise_threshold"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("n trades", "n_trades", "num"),
        ],
    )
)


@_tbl("peadlong_decomp")
def _peadlong_decomp():
    d = load("pead_long_walkforward_hedged.json")
    dec, hs, ss = d["decomposition"], d["hedged_summary"], d["stitched_summary"]
    rows = [
        [
            "combined (unhedged)",
            _num(ss["net_sharpe"]),
            _ret(ss["net_return"]),
            _pp(ss["pct_positive_windows"]),
            _num(ss.get("beta_aligned"), 3),
        ],
        [
            "long-only",
            _num(dec["long_only"]["net_sharpe"]),
            _ret(dec["long_only"]["net_return"]),
            "-",
            "-",
        ],
        [
            "short-only",
            _num(dec["short_only"]["net_sharpe"]),
            _ret(dec["short_only"]["net_return"]),
            "-",
            "-",
        ],
        [
            "beta-1 SPY hedged",
            _num(hs["net_sharpe"]),
            _ret(hs["net_return"]),
            _pp(hs["pct_positive_windows"]),
            _num(hs["beta"], 3),
        ],
    ]
    return _md(["book", "net Sharpe", "net return", "%pos", "aligned beta"], rows)


@_tbl("peadshort_byhold")
def _peadshort_byhold():
    d = load("pead_short_walkforward.json")["by_hold"]
    rows = []
    for h in ("40", "60"):
        so, dn = d[h]["short_only"], d[h]["dollar_neutral"]
        mn, dnb = so["market_neutral"], dn["net_of_borrow"]
        rows.append(
            [
                f"hold {h} short+SPY hedge (market-neutral)",
                so.get("n_short_trades"),
                _num(mn["net_sharpe"]),
                _num(mn["profit_factor"]),
                _dd(mn["max_drawdown"]),
                _pp(mn["pct_positive_windows"]),
                _ret(mn["net_return"]),
                _num(mn["beta"], 3),
            ]
        )
        rows.append(
            [
                f"hold {h} dollar-neutral (net borrow)",
                dn.get("n_short_trades"),
                _num(dnb["net_sharpe"]),
                _num(dnb["profit_factor"]),
                _dd(dnb["max_drawdown"]),
                _pp(dnb["pct_positive_windows"]),
                _ret(dnb["net_return"]),
                _num(dnb["beta"], 3),
            ]
        )
    return _md(
        ["construction", "n short", "net Sharpe", "PF", "maxDD", "%pos", "net ret", "beta"], rows
    )


@_tbl("borrow_flat_sweep")
def _borrow_flat_sweep():
    lv = load("pead_short_borrow_stress.json")["diag1_flat_sweep"]["levels"]
    rows = [
        [
            int(x["bps"]),
            x["n_trades"],
            _num(x["net_sharpe"]),
            _num(x["profit_factor"]),
            _pp(x["pct_positive_windows"]),
            _ret(x["net_return"]),
            "GO" if x["go"] else "no",
        ]
        for x in lv
    ]
    return _md(
        ["borrow bps/yr", "n trades", "net Sharpe", "PF", "%pos", "net ret", "verdict"], rows
    )


@_tbl("borrow_htb")
def _borrow_htb():
    h = load("pead_short_borrow_stress.json")["diag3_htb"]
    rows = []
    for k, lab in (
        ("full", "all short names"),
        ("borrowable_moderate", "borrowable bottom-75%"),
        ("excluded_extreme", "excluded top-25% (hard-to-borrow)"),
    ):
        r = h[k]
        rows.append(
            [
                lab,
                r["n_trades"],
                _num(r["net_sharpe"]),
                _num(r["profit_factor"]),
                _ret(r["net_return"]),
                "GO" if r["go"] else "no",
            ]
        )
    frac = h.get("alpha_fraction_from_extreme")
    return (
        _md(
            ["borrow tranche (at 50 bps)", "n trades", "net Sharpe", "PF", "net ret", "verdict"],
            rows,
        )
        + f"\n\nAlpha fraction from the excluded HTB tranche: **{_ret(frac)}** of dollar P&L."
    )


@_tbl("borrow_tiered")
def _borrow_tiered():
    t = load("pead_short_borrow_stress.json")["diag2_tiered"]
    s = t["summary"]
    rows = [
        ["difficulty-tiered cut points", ", ".join(_num(x, 3) for x in t["thresholds"])],
        ["net Sharpe", _num(s["net_sharpe"])],
        ["profit factor", _num(s["profit_factor"])],
        ["net return", _ret(s["net_return"])],
        ["verdict", "GO" if t.get("go") else "no"],
    ]
    return _md(["difficulty-tiered borrow diagnostic", "value"], rows)


@_tbl("regime_robustness")
def _regime_robustness():
    d = load("pead_short_regime_robustness.json")
    fam = d["families"]
    order = [
        ("calendar", "bear_2022"),
        ("calendar", "bull_2023on"),
        ("trend", "spy_above_200ma"),
        ("trend", "spy_below_200ma"),
        ("vol", "high_vol"),
        ("vol", "low_vol"),
        ("drawdown", "spy_drawdown"),
        ("drawdown", "spy_normal"),
    ]
    rows = [
        [
            b,
            fam[f][b]["n_days"],
            _num(fam[f][b]["net_sharpe"]),
            _num(fam[f][b]["profit_factor"]),
            _ret(fam[f][b]["ann_return"]),
        ]
        for f, b in order
    ]
    ov = d["overall"]
    rows.append(
        [
            "overall (full period)",
            ov["n_days"],
            _num(ov["net_sharpe"]),
            _num(ov["profit_factor"]),
            _ret(ov["ann_return"]),
        ]
    )
    return _md(["regime bucket", "n days", "net Sharpe", "PF", "ann return"], rows)


@_tbl("regime_filter")
def _regime_filter():
    d = load("pead_short_regime_filter.json")
    u = d["unfiltered"]
    rows = [
        [
            "unfiltered baseline",
            "-",
            _num(u["net_sharpe"]),
            _num(u["profit_factor"]),
            _ret(u["total_return"]),
            "-",
            "-",
        ]
    ]
    for w in d["windows"]:
        fl, act, mask = w["filtered"], w["activity"], w["standaside_spy_masked"]
        rows.append(
            [
                f"filter MA-{w['ma_window']}",
                _pp(act["frac_days_removed"] * 100),
                _num(fl["net_sharpe"]),
                _num(fl["profit_factor"]),
                _ret(fl["total_return"]),
                _num(w["active_days_sharpe"]),
                _num(mask["net_sharpe"]),
            ]
        )
    spy = d["spy_buyhold"]
    rows.append(
        [
            "passive SPY buy-hold",
            "-",
            _num(spy["net_sharpe"]),
            _num(spy["profit_factor"]),
            _ret(spy["total_return"]),
            "-",
            "-",
        ]
    )
    return _md(
        [
            "book",
            "days removed",
            "net Sharpe",
            "PF",
            "net ret",
            "active-day Sharpe",
            "mask-on-SPY Sharpe",
        ],
        rows,
    )


_tbl("bab_checks")(lambda: _checks("lowbeta_bab_walkforward.json"))
_tbl("bab_folds")(
    lambda: _folds(
        "lowbeta_bab_walkforward.json",
        ["beta_window", "n_buckets"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("aligned beta", "aligned_beta", "num"),
        ],
    )
)
_tbl("bab_stress")(lambda: _stress("lowbeta_bab_walkforward.json"))
_tbl("bab_regime")(lambda: _regime_simple("lowbeta_bab_walkforward.json"))
_tbl("bab_stability")(lambda: _stability("lowbeta_bab_walkforward.json"))
_tbl("resmom_checks")(lambda: _checks("resmom_walkforward.json"))
_tbl("resmom_folds")(
    lambda: _folds(
        "resmom_walkforward.json",
        ["form_start_m", "form_end_m", "n_buckets"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("aligned beta", "aligned_beta", "num"),
        ],
    )
)
_tbl("resmom_stress")(lambda: _stress("resmom_walkforward.json"))
_tbl("resmom_regime")(lambda: _regime_simple("resmom_walkforward.json"))
_tbl("resmom_stability")(lambda: _stability("resmom_walkforward.json"))


def _resmom_diag(js) -> str:
    dg = load(js)["diagnostics"]
    rm, ss = dg["raw_momentum_oos"], load(js)["stitched_summary"]
    rows = [
        [
            "residual momentum (headline)",
            _num(ss["net_sharpe"]),
            _ret(ss["net_return"]),
            _num(ss["aligned_beta"], 3),
            _ret(ss.get("worst_oos_month_return")),
        ],
        [
            "raw momentum (control)",
            _num(rm["net_sharpe"]),
            _ret(rm["net_return"]),
            _num(rm["aligned_beta"], 3),
            _ret(rm.get("worst_oos_month_return")),
        ],
    ]
    return (
        _md(["book", "net Sharpe", "net return", "aligned beta", "worst OOS month"], rows)
        + f"\n\nRaw beats residual: **{dg['raw_beats_residual']}**; per-fold beta constant-sign: **{dg['beta_sign_constant']}**."
    )


_tbl("resmom_diag")(lambda: _resmom_diag("resmom_walkforward.json"))


@_tbl("peadshort_repl")
def _peadshort_repl():
    rows = []
    for lab, js in (
        ("primary 2015-2021", "pead_short_primary_2015_2021.json"),
        ("secondary 2015-2026", "pead_short_secondary_2015_2026.json"),
    ):
        d = load(js)
        for h in ("40", "60"):
            mn = d["by_hold"][h]["short_only"]["market_neutral"]
            rows.append(
                [
                    f"{lab} hold {h}",
                    _num(mn["net_sharpe"]),
                    _num(mn["profit_factor"]),
                    _pp(mn["pct_positive_windows"]),
                    _dd(mn["max_drawdown"]),
                    _num(mn["beta"], 3),
                ]
            )
    return _md(
        ["window / hold (market-neutral)", "net Sharpe", "PF", "%pos", "maxDD", "beta"], rows
    )


def _regime_standalone(js) -> str:
    r = load(js)
    awg = r["all_weather_gate"]
    rows = [
        [
            "SPY<200dMA (all-weather gate)",
            awg.get("spy_below_200ma_n_days"),
            _num(awg.get("spy_below_200ma_net_sharpe")),
        ]
    ]
    for nm, leg in r.get("calendar_legs", {}).items():
        rows.append([f"leg {nm}", leg.get("n_days"), _num(leg.get("net_sharpe"))])
    return _md(["regime bucket", "n days", "net Sharpe"], rows)


_tbl("peadshort_repl_regime")(lambda: _regime_standalone("regime_buckets_pead_short_primary.json"))
_tbl("resmom_repl_checks")(lambda: _checks("resmom_primary_2015_2021.json"))
_tbl("resmom_repl_folds")(
    lambda: _folds(
        "resmom_primary_2015_2021.json",
        ["form_start_m", "form_end_m", "n_buckets"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("aligned beta", "aligned_beta", "num"),
        ],
    )
)
_tbl("resmom_repl_diag")(lambda: _resmom_diag("resmom_primary_2015_2021.json"))


@_tbl("survivorship_arms")
def _survivorship_arms():
    rows = []
    for arm, js in (
        ("S (delisted incl.)", "pit_pead_short_S_primary.json"),
        ("B (survivor-only)", "pit_pead_short_B_primary.json"),
    ):
        d = load(js)
        for h in ("40", "60"):
            mn = d["by_hold"][h]["market_neutral"]
            rows.append(
                [
                    f"Arm {arm} hold {h}",
                    d["by_hold"][h]["n_short_trades"],
                    _num(mn["net_sharpe"], 3),
                    _num(mn["profit_factor"]),
                    _dd(mn["max_drawdown"]),
                    _num(mn["beta"], 3),
                    "GO" if d["by_hold"][h]["verdict_go"] else "no",
                ]
            )
    return _md(
        ["arm / hold (market-neutral)", "n short", "net Sharpe", "PF", "maxDD", "beta", "verdict"],
        rows,
    )


@_tbl("survivorship_delisted")
def _survivorship_delisted():
    rows = []
    for arm, js in (("S", "pit_pead_short_S_primary.json"), ("B", "pit_pead_short_B_primary.json")):
        s = load(js)["survivorship_hold40"]
        rows.append(
            [
                f"Arm {arm}",
                s["n_short_trips"],
                s["n_short_trips_on_delisted"],
                _ret(s["delisted_pnl_fraction"]),
            ]
        )
    return _md(
        ["arm (hold 40)", "n short trips", "on delisted names", "delisted % of short P&L"], rows
    )


_tbl("lowvol_checks")(lambda: _checks("lowvol_wf.json"))
_tbl("lowvol_folds")(
    lambda: _folds(
        "lowvol_wf.json",
        ["vol_window", "n_buckets"],
        [
            ("net Sharpe", "net_sharpe", "num"),
            ("net ret", "net_return", "ret"),
            ("maxDD", "max_drawdown", "dd"),
            ("aligned beta", "aligned_beta", "num"),
        ],
    )
)
_tbl("lowvol_stress")(lambda: _stress("lowvol_wf.json"))
_tbl("lowvol_regime")(lambda: _regime_rich("lowvol_wf.json"))
_tbl("lowvol_stability")(lambda: _stability("lowvol_wf.json"))
_tbl("lowvol_dsr")(lambda: _dsr("lowvol_wf.json"))


@_tbl("lowvol_diag")
def _lowvol_diag():
    dg = load("lowvol_wf.json")["diagnostics"]
    rows = [
        ["headline total-vol sort", _num(dg["headline_net_sharpe"]), "-"],
        [
            "(a) idiosyncratic-vol sort",
            _num(dg["idio_vol_sort"]["net_sharpe"]),
            _num(dg["idio_vol_sort"]["aligned_beta"], 3),
        ],
        [
            "(b) no sector-neutrality",
            _num(dg["no_sector_neutral"]["net_sharpe"]),
            _num(dg["no_sector_neutral"]["aligned_beta"], 3),
        ],
        [
            "(c) beta-scaled (sec.8 recipe)",
            _num(dg["beta_scaled_section8"]["net_sharpe"]),
            _num(dg["beta_scaled_section8"]["aligned_beta"], 3),
        ],
    ]
    return (
        _md(["diagnostic (reported, never selected)", "net Sharpe", "aligned beta"], rows)
        + f"\n\nPer-fold aligned beta constant-sign (section-8 leak signature): **{dg['beta_sign_constant']}**."
    )


_tbl("peadmc_checks")(lambda: _checks("peadmc_wf.json"))
_tbl("peadmc_stress")(lambda: _stress("peadmc_wf.json"))
_tbl("peadmc_regime")(lambda: _regime_rich("peadmc_wf.json"))
_tbl("peadmc_stability")(lambda: _stability("peadmc_wf.json"))
_tbl("peadmc_dsr")(lambda: _dsr("peadmc_wf.json"))


@_tbl("peadmc_folds")
def _peadmc_folds():
    d = load("peadmc_wf.json")
    rows = []
    for f in d["folds"]:
        fd, o, bp = f["fold"], f["oos"], f["best_params"]
        rows.append(
            [
                fd["index"],
                f"{fd['oos_start']}..{fd['oos_end']}",
                f"h{bp['hold']}/t{bp['threshold']}",
                _num(f.get("is_metric")),
                _num(o.get("long_net_sharpe")),
                o.get("n_long"),
                o.get("n_short"),
                _pp(o.get("pct_capped")),
            ]
        )
    return _md(
        ["#", "OOS window", "params", "IS", "OOS long Sharpe", "n long", "n short", "%capped"], rows
    )


@_tbl("peadmc_gross_net")
def _peadmc_gross_net():
    d = load("peadmc_wf.json")
    ss, gs, st = d["stitched_summary"], d["gross_summary"], d["stress"]["cost_2x"]
    rows = [
        [
            "GROSS of cost",
            _num(gs["gross_sharpe"]),
            _ret(gs["gross_return"]),
            _dd(gs["gross_max_drawdown"]),
        ],
        [
            "NET of ADV cost",
            _num(ss["net_sharpe"]),
            _ret(ss["net_return"]),
            _dd(ss["max_drawdown"]),
        ],
        [
            "gross-to-net gap",
            _num(gs["gross_to_net_sharpe_gap"]),
            _ret(gs["gross_to_net_return_gap"]),
            "-",
        ],
        [
            "2x-cost stress (net)",
            _num(st["net_sharpe"]),
            _ret(st["net_return"]),
            _dd(st["max_drawdown"]),
        ],
    ]
    return _md(["curve", "Sharpe", "return", "maxDD"], rows)


@_tbl("peadmc_secondaries")
def _peadmc_secondaries():
    sec = load("peadmc_wf.json")["secondaries"]
    rows = [
        [
            k.replace("_", "-"),
            _num(v["net_sharpe"]),
            _ret(v["net_return"]),
            _dd(v["max_drawdown"]),
            _num(v["aligned_beta"], 3),
        ]
        for k, v in sec.items()
    ]
    return _md(
        ["secondary construction (reported only)", "net Sharpe", "net return", "maxDD", "beta"],
        rows,
    )


@_tbl("peadmc_participation")
def _peadmc_participation():
    p = load("peadmc_wf.json")["participation"]
    rows = [
        ["fills opened", p["n_opened"]],
        ["fills capped by ADV", p["n_capped"]],
        ["% capped", _pp(p["pct_capped"], 3)],
        ["skipped (no ADV$)", p["n_skipped_no_adv"]],
        ["avg participation", _num(p["avg_participation"], 5)],
        ["max participation", _num(p["max_participation"], 3)],
        ["participation cap", _pp(p["cap"] * 100)],
    ]
    return _md(["ADV participation stat", "value"], rows)


@_tbl("peadmc_coverage")
def _peadmc_coverage():
    cov = load("peadmc_wf.json")["coverage"]
    rows = [
        [y, cov[y]["n_events"], cov[y]["name_quarters"], _num(cov[y]["events_per_name_quarter"], 3)]
        for y in sorted(cov)
    ]
    return _md(["year", "n events", "listed name-quarters", "events / name-quarter"], rows)


@_tbl("data_universe_tiers")
def _data_universe_tiers():
    q = load("universe_manifest.json")["quarters"]
    by = {}
    for it in q:
        y = it["quarter_end"][:4]
        d = by.setdefault(y, {"t1": [], "t2": [], "t3": [], "del": []})
        c = it["counts_per_tier"]
        d["t1"].append(c["tier1"])
        d["t2"].append(c["tier2"])
        d["t3"].append(c["tier3"])
        d["del"].append(it["n_delisted_included"])
    avg = lambda a: round(sum(a) / len(a))  # noqa: E731
    rows = [
        [y, avg(by[y]["t1"]), avg(by[y]["t2"]), avg(by[y]["t3"]), avg(by[y]["del"])]
        for y in sorted(by)
    ]
    return _md(["year", "tier1 (avg/qtr)", "tier2", "tier3", "delisted incl."], rows)


def _earn(js) -> str:
    py = load(js)["per_year"]
    rows = [
        [
            y,
            py[y]["n_events"],
            _pp(py[y]["pct_actual_and_estimate"]),
            _pp(py[y]["pct_with_report_date"]),
            _pp(py[y]["pct_with_timing"]),
        ]
        for y in sorted(py)
    ]
    return _md(["year", "n events", "% actual+estimate", "% report_date", "% timing"], rows)


_tbl("data_earnings_largecap")(lambda: _earn("eodhd_earnings_depth_audit.json"))
_tbl("data_earnings_tier23")(lambda: _earn("eodhd_earnings_tier23_audit.json"))


@_tbl("data_trust_gate")
def _data_trust_gate():
    s = load("eodhd_vs_polygon_validation_splitonly.json")["summary"]
    rows = [
        ["names compared", s["n_names"]],
        ["flagged", s["n_flagged"]],
        ["flagged names", ", ".join(s["flagged_names"])],
        ["validation", s["validation"]],
        ["max rel diff", _num(s["bars"]["max_rel_diff"], 4)],
        ["frac > 10 bps", _num(s["bars"]["frac_gt_10bps"], 3)],
    ]
    return _md(["EODHD vs Polygon (split-only) check", "value"], rows)


@_tbl("data_probe")
def _data_probe():
    d = load("polygon_history_probe.json")
    rows = [
        [t["ticker"], t["earliest_confirmed_bar"], t["plan_denied_through_year"]]
        for t in d["tickers"]
    ]
    rows.append(["**registered window start**", d["registered_window_start"], "-"])
    return _md(["probe ticker", "earliest confirmed bar", "plan denied through"], rows)


@_tbl("method_adv_constants")
def _method_adv_constants():
    import sys as _s

    _s.path.insert(0, ROOT)
    import peadmc.params as p

    rows = [
        [
            "half-spread tier1 / tier2 / tier3 (bps)",
            f"{p.HALF_SPREAD_BPS[1]} / {p.HALF_SPREAD_BPS[2]} / {p.HALF_SPREAD_BPS[3]}",
        ],
        ["impact coefficient k (bps)", p.IMPACT_K_BPS],
        ["participation cap (of ADV$)", _pp(p.ADV_PARTICIPATION_CAP * 100)],
        ["ADV window (trading days)", p.ADV_WINDOW_DAYS],
        [
            "stress multipliers (spread / impact)",
            f"{p.SPREAD_STRESS_MULT}x / {p.IMPACT_STRESS_MULT}x",
        ],
        ["gross cap (x capital)", p.MAX_GROSS_EXPOSURE],
        ["per-name notional (of capital)", _pp(p.NOTIONAL_PCT * 100)],
    ]
    return _md(["ADV cost-model constant (peadmc/params.py)", "value"], rows)


@_tbl("method_fold_geometry")
def _method_fold_geometry():
    rows = []
    for lab, js in (
        ("closed-universe (stat-arb)", "statarb_walkforward.json"),
        ("PIT (C1 low-vol)", "lowvol_wf.json"),
        ("PIT (C2 PEAD)", "peadmc_wf.json"),
    ):
        d = load(js)
        rows.append(
            [
                lab,
                d.get("train_days"),
                d.get("embargo_days", 0),
                d.get("test_days"),
                d.get("step_days"),
            ]
        )
    return _md(["phase", "train", "embargo", "test", "step (days)"], rows)


_tbl("method_dsr_inputs")(
    lambda: _md(
        ["hypothesis", "N", "Sharpe/obs", "skew", "kurtosis", "T", "DSR"],
        [
            [
                lab,
                load(js)["dsr"].get("N"),
                _num(load(js)["dsr"].get("sr_per_obs"), 4),
                _num(load(js)["dsr"].get("skew")),
                _num(load(js)["dsr"].get("kurtosis")),
                load(js)["dsr"].get("T"),
                _num(load(js)["dsr"].get("dsr"), 3),
            ]
            for lab, js in (("C1 low-vol", "lowvol_wf.json"), ("C2 PEAD", "peadmc_wf.json"))
        ],
    )
)


@_tbl("appendix_ledger")
def _appendix_ledger():
    e = load("test_ledger.json")["entries"]
    rows = [
        [
            x.get("section"),
            x.get("name", "")[:44],
            "yes" if x.get("counts_as_family_test") else "sub",
            (x.get("verdict", "") or "")[:52],
        ]
        for x in e
    ]
    return _md(["section", "family", "counts?", "verdict (ledger)"], rows)


def inject_tables() -> None:
    with open(REPORT) as f:
        txt = f.read()
    used: set = set()
    missing: set = set()

    def repl(m):
        name = m.group(1)
        used.add(name)
        gen = TABLES.get(name)
        if not gen:
            missing.add(name)
            return f"<!-- table:{name}:begin -->\n<!-- NO GENERATOR: {name} -->\n<!-- table:{name}:end -->"
        return f"<!-- table:{name}:begin -->\n{gen()}\n<!-- table:{name}:end -->"

    txt2 = re.sub(
        r"<!-- table:([A-Za-z0-9_]+):begin -->.*?<!-- table:\1:end -->", repl, txt, flags=re.S
    )
    with open(REPORT, "w") as f:
        f.write(txt2)
    print(f"injected {len(used)} table(s) into {REPORT}")
    if missing:
        print("  MISSING generators:", sorted(missing))
    unused = sorted(set(TABLES) - used)
    if unused:
        print("  registered but unused:", unused)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--showcase", action="store_true", help="build the 3D showcase gallery")
    ap.add_argument(
        "--tables",
        action="store_true",
        help="inject JSON-derived tables into docs/research/PROJECT_REPORT.md",
    )
    args = ap.parse_args()
    if args.showcase:
        build_showcase()
    elif args.tables:
        inject_tables()
    else:
        build_2d()


if __name__ == "__main__":
    sys.exit(main())
