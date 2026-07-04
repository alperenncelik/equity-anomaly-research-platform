# Figures

All figures are regenerated purely from the committed `results/*.json` artifacts (no new
computation), so each traces to the same evidence as the log tables. Regenerate all with:

```
python scripts/make_research_figures.py
```

Each PNG has its source JSON stamped in the lower-left corner.

| figure | shows | source JSON |
|---|---|---|
| `01_pairs_walkforward_equity.png` | Pairs walk-forward stitched-OOS equity drifting below 100 (net Sharpe −0.87) — **NO EDGE**. | `results/pairs_walkforward.json` |
| `02_statarb_walkforward_equity.png` | Stat-arb walk-forward stitched OOS, net **and** gross both negative — IS folds collapsed OOS → **NO-GO** (overfit). | `results/statarb_walkforward.json` |
| `03_pead_long_capped_vs_diversified.png` | PEAD-long sizing: the 1.5× hard gross cap (concentrated) vs the diversified per-position delever (the validated book) — same edge, cleaner risk. | `results/pead_long_walkforward_{capped,diversified}.json` |
| `04_pead_long_hedged_collapse.png` | **The headline bug-and-finding:** unhedged PEAD-long compounds to +42% (looks like alpha), but β1-SPY-hedging collapses it to −15% — the "edge" was **bull beta** (aligned β +0.34, not the reported ≈0). | `results/pead_long_walkforward_hedged.json` |
| `05_pead_short_borrow_sweep.png` | PEAD-short (market-neutral) net Sharpe vs assumed flat borrow — stays above the 0.3 bar out to ≥750 bps → **borrow-robust** (borrow is a disclosed stress assumption, not a feed). | `results/pead_short_borrow_stress.json` |
| `06_pead_short_regime_buckets.png` | PEAD-short hedged mean return by regime — **positive in bull/up-trend, NEGATIVE in the 2022 bear (Sharpe −1.58) and below the 200-day MA (−0.58)** → **bull-conditional**, not all-weather. | `results/pead_short_regime_robustness.json` |

Exact reproduce commands for the underlying JSONs are in
[`../../results/README.md`](../../../results/README.md).
