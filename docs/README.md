# Documentation index

Start with the repo root [`README.md`](../README.md) (quickstart, runbook) and
[`ARCHITECTURE.md`](../ARCHITECTURE.md) (pipeline, design principles). Agent rules live in
[`CLAUDE.md`](../CLAUDE.md); contributor workflow in [`CONTRIBUTING.md`](../CONTRIBUTING.md).

The tree is grouped by audience: **`platform/`** (how the live system works), **`research/`**
(the edge-search program, its reports, figures, and gallery), **`ml/`** (the offline meta-labeling
track), and **`archive/`** (dated handoff notes).

## platform/ — subsystem reference

| doc | covers |
|---|---|
| [`platform/ENVIRONMENT.md`](platform/ENVIRONMENT.md) | complete environment-variable reference |
| [`platform/cookbooks.md`](platform/cookbooks.md) | recipes: add a data provider / broker / feature / agent |
| [`platform/data-layer.md`](platform/data-layer.md) | market-data service, cache, rate limiting, providers |
| [`platform/ai-layer.md`](platform/ai-layer.md) | FeatureSet, LLM providers, reasoning-at-the-edge contract |
| [`platform/risk-management.md`](platform/risk-management.md) | rule engine, limits, live monitor |
| [`platform/brokers.md`](platform/brokers.md) | broker interface + adapters (Alpaca, IBKR stub) |
| [`platform/analytics.md`](platform/analytics.md) | trade journal, metrics, daily performance report |
| [`platform/backtest.md`](platform/backtest.md) | offline point-in-time backtester (dev-only, pairs) |
| [`platform/parameter_rationale.md`](platform/parameter_rationale.md) | why the live strategy/risk parameters are what they are |
| [`platform/pead-data-quality.md`](platform/pead-data-quality.md) | PEAD earnings data-quality gates |

## research/ — the edge-search program

Read in this order:

1. [`research/RESEARCH_SUMMARY.md`](research/RESEARCH_SUMMARY.md) — one-page verdict of the whole program
2. [`research/edge-research-log.md`](research/edge-research-log.md) — the full pre-registered narrative (sections 1-14); the canonical record
3. [`research/PROJECT_REPORT.md`](research/PROJECT_REPORT.md) — the end-of-phase thesis report ([PDF](research/PROJECT_REPORT.pdf)): all 11 family tests, the three failure archetypes, robustness, discussion
4. [`../results/`](../results/README.md) — committed evidence JSONs + exact reproduce commands
5. [Interactive results gallery](research/showcase/index.html) — self-contained 3D showcase (11 OOS ribbons, verdict wall, regime landscape, fold field, cost grid); presentation supplement, canonical record is the log
6. [`research/figures/report/`](research/figures/report/) — the 9 thesis figures F1-F9, rendered from `../results/*.json` by [`scripts/make_report_figures.py`](../scripts/make_report_figures.py); [`research/figures/`](research/figures/) also holds the earlier per-strategy charts

Pre-registration memos and PIT-phase infrastructure:

| doc | covers |
|---|---|
| [`research/hypothesis-proposals-2026-07.md`](research/hypothesis-proposals-2026-07.md) | first committee memo (betting-against-beta / H1, residual momentum / H2) |
| [`research/hypothesis-proposals-2026-07b.md`](research/hypothesis-proposals-2026-07b.md) | second committee memo (defensive low-volatility / C1, small/mid-cap PEAD / C2; weekly reversal / C3, rejected at memo stage) |
| [`research/pit-universe.md`](research/pit-universe.md) | point-in-time investable universe (delisted included; dollar-volume tiers; delisting rule) |
| [`research/dsr-rule.md`](research/dsr-rule.md) | program rule: every verdict reports a Deflated Sharpe Ratio vs the trial ledger; a GO requires DSR >= 0.95 |
| [`research/survivorship-delta-experiment-2026-07.md`](research/survivorship-delta-experiment-2026-07.md) | pre-registered experiment (family test #9): does removing survivorship bias change PEAD-short's verdict? |

**Strategy register (descriptive name leads; registration code second).** Codes are immutable
registration keys (ledger, `params.py`, log section headers, result filenames); presentation
surfaces lead with the descriptive name.

| Descriptive name | Code | Package | Log section | Verdict |
|---|---|---|---|---|
| Betting-against-beta (sector-neutral BAB) | H1 | `lowbeta/` | 8 | NO-GO |
| Residual momentum | H2 | `resmom/` | 9 (replication 11) | NO-GO |
| Defensive low-volatility | C1 | `lowvol/` | 13 | NO-GO |
| Small/mid-cap PEAD (cost-survival test) | C2 | `peadmc/` | 14 | NO-GO |
| Weekly reversal (rejected at memo stage) | C3 | n/a | -- | rejected at memo stage |

Rebuild the figures, report tables, gallery, and PDF from `../results/*.json`:
`python scripts/make_report_figures.py` (figures) · `--tables` (report tables) · `--showcase`
(gallery) · `bash scripts/render_report.sh` (PDF).

Note: registered `params.py` docstrings and historical log text may reference pre-2026-07 doc
paths; registered artifacts are kept byte-identical after registration by design.

## ml/ — meta-labeling track (shadow mode)

| doc | covers |
|---|---|
| [`ml/ml-phase0-brief.md`](ml/ml-phase0-brief.md) | phase-0 goal + design brief |
| [`ml/ml-capture.md`](ml/ml-capture.md) | phase 0: leak-free dataset capture |
| [`ml/ml-phase1.md`](ml/ml-phase1.md) | phase 1: offline meta-labeling harness (dataset, walk-forward, trainer) |
| [`ml/ml-phase2.md`](ml/ml-phase2.md) | phase 2: shadow-mode scoring (model card + pure-numpy live scorer) |

## archive/

[`archive/`](archive/README.md) — dated session handoff notes (historical, unedited).
