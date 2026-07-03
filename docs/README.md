# Documentation index

Start with the repo root [`README.md`](../README.md) (quickstart, runbook) and
[`ARCHITECTURE.md`](../ARCHITECTURE.md) (pipeline, design principles). Agent
rules live in [`CLAUDE.md`](../CLAUDE.md); contributor workflow in
[`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Platform (subsystem reference)

| doc | covers |
|---|---|
| [`ENVIRONMENT.md`](ENVIRONMENT.md) | complete environment-variable reference |
| [`cookbooks.md`](cookbooks.md) | recipes: add a data provider / broker / feature / agent |
| [`data-layer.md`](data-layer.md) | market-data service, cache, rate limiting, providers |
| [`ai-layer.md`](ai-layer.md) | FeatureSet, LLM providers, reasoning-at-the-edge contract |
| [`risk-management.md`](risk-management.md) | rule engine, limits, live monitor |
| [`brokers.md`](brokers.md) | broker interface + adapters (Alpaca, IBKR stub) |
| [`analytics.md`](analytics.md) | trade journal, metrics, daily performance report |
| [`backtest.md`](backtest.md) | offline point-in-time backtester (dev-only, pairs) |
| [`parameter_rationale.md`](parameter_rationale.md) | why the live strategy/risk parameters are what they are |
| [`pead-data-quality.md`](pead-data-quality.md) | PEAD earnings data-quality gates |

## Research program (2022-01 → 2026-06 edge search)

Read in this order:

1. [`RESEARCH_SUMMARY.md`](RESEARCH_SUMMARY.md) — one-page verdict of the whole program
2. [`edge-research-log.md`](edge-research-log.md) — the full pre-registered narrative (§1 pairs · §2 stat-arb · §3 PEAD long · §4 PEAD short · §5 borrow stress · §6 regime robustness · §7 regime-filter rejection)
3. [`../results/`](../results/README.md) — committed evidence JSONs + exact reproduce commands
4. [`figures/`](figures/) — key charts referenced by the log
5. [`hypothesis-proposals-2026-07.md`](hypothesis-proposals-2026-07.md) — next-hypothesis pre-registration memo (proposal stage; no results)

**End-of-phase deliverables (2026-07).** The edge search concluded at 11 pre-registered family
tests (log sections 1-14), zero all-weather deployable survivors:

- [`PROJECT_REPORT.md`](PROJECT_REPORT.md) -- thesis-style report of all 11 family tests (data, methodology, per-family results, three failure archetypes, robustness, discussion)
- [Interactive results gallery](showcase/index.html) -- self-contained 3D showcase: 11 stitched OOS equity ribbons, verdict wall, regime landscape, fold field, C2 cost grid (presentation supplement; canonical record is `edge-research-log.md`)
- [`figures/report/`](figures/report/) -- the 9 thesis figures F1-F9, each rendered from `results/*.json` by `scripts/make_report_figures.py`

### Next phase — PIT universe + anti-p-hacking

| doc | covers |
|---|---|
| [`pit-universe.md`](pit-universe.md) | point-in-time investable universe (delisted included; dollar-volume tiers; delisting rule) — infrastructure for the next phase |
| [`dsr-rule.md`](dsr-rule.md) | program rule: every future verdict reports a Deflated Sharpe Ratio vs the trial ledger; a GO requires DSR >= 0.95 |
| [`survivorship-delta-experiment-2026-07.md`](survivorship-delta-experiment-2026-07.md) | pre-registered experiment (family test #9): does removing survivorship bias change PEAD-short's verdict? — the decisive first test on the PIT universe |

## ML meta-labeling track (shadow mode)

| doc | covers |
|---|---|
| [`ml-phase0-brief.md`](ml-phase0-brief.md) | phase-0 goal + design brief |
| [`ml-capture.md`](ml-capture.md) | phase 0: leak-free dataset capture |
| [`ml-phase1.md`](ml-phase1.md) | phase 1: offline meta-labeling harness (dataset, walk-forward, trainer) |
| [`ml-phase2.md`](ml-phase2.md) | phase 2: shadow-mode scoring (model card + pure-numpy live scorer) |

## Archive

[`archive/`](archive/README.md) — dated session handoff notes (historical, unedited).
