# CLAUDE.md — agent context

Context for AI agents working on this repo. Read this + [ARCHITECTURE.md](ARCHITECTURE.md)
before changing code. For the research program's state, read
[docs/research/RESEARCH_SUMMARY.md](docs/research/RESEARCH_SUMMARY.md) first.

**Current state / where to start.** Read
[docs/research/RESEARCH_SUMMARY.md](docs/research/RESEARCH_SUMMARY.md) for the research state, and
[docs/archive/2026-07-16-handoff-cbop-op-exploration.md](docs/archive/2026-07-16-handoff-cbop-op-exploration.md)
(with its 2026-07-17 / 2026-07-18 continuations) for the latest session arc: the 2026-07 exploratory
findings and the pivot to EXECUTION-COST REDUCTION. That arc added a configurable `execution_mode`
(default `market_on_open` -- byte-equivalent to today; options `midday_market` / `market_on_close`,
see `execution/mode.py`); the plan is to run `midday_market` for the 1 Aug rebalance as a natural
experiment (step C) that measures realized execution cost BY MODE against the July open baseline.

## What this is

Two halves, firewalled from each other:

1. **A paper-first systematic trading platform**: pure-quant strategies → LLM
   reasoning over a precomputed `FeatureSet` → hard rule-based risk → human
   Telegram gate (ControlChannel) → pluggable broker → trade journal + daily
   report. LangGraph drives the pipeline; Redis Stack checkpoints it.
2. **A pre-registered edge-research program** (offline harnesses, never imported
   by the scheduler): 12 REGISTERED family tests (trial ledger N=12), zero
   all-weather deployable survivors -- the last registered test, GP gross-
   profitability quality, is section 15 / family test #12 and is a NO-GO on the
   DSR gate. Canonical record: `docs/research/edge-research-log.md` (sections
   1-15 plus dated exploratory addenda); thesis report:
   `docs/research/PROJECT_REPORT.md`. A 2026-07 EXPLORATORY off-ledger arc (all
   NO) followed: CbOP + raw operating profitability (the profitability cross-
   section DECAYED post-2020), investment / asset-growth CMA (a counter-cyclical
   regime bet, not an all-weather edge), an EODHD data-quality forensics check
   (the decay is REAL, not a data artifact -> Sharadar deprioritized), and a
   realized-execution-cost finding (~52 bps one-way measured on our live GP fills
   vs the ~15 bps the backtests assume). A 2026-07-25 insider arc then closed the
   same loop on an UNEXPLORED data class: an EODHD entitlement audit (intraday
   403 -- the Polygon wall stands) -> SEC EDGAR bulk Form-4 pivot (EODHD's feed is
   survivorship-biased at the source) -> a cluster-buy event study where the drift
   is REAL (market-adjusted CAR-60 +2.47%, t=4.63) but FAILS the pre-declared
   decay gate (net Sharpe +0.462 pre-2021 vs -0.245 post-2021), which makes
   post-publication decay confirmed on a THIRD mechanistically independent data
   class and sharpens the meta-finding to "PUBLISHED anomalies are exhausted at
   our scale". Net: the daily fundamental +
   simple-microstructure cross-section looks EXHAUSTED at this scale, so the
   current frontier is EXECUTION-COST REDUCTION, not new alpha. No autonomous
   real-money deployment is claimed or configured.

## Non-negotiable rules

1. **Additive, not rewrites.** New interfaces/adapters; preserve behavior; keep
   all existing tests green; the offline pipeline (`tests/test_pipeline_offline.py`)
   must stay PASS. Do not change pipeline topology or strategy *ideas*.
2. **No fabricated data / LLM-produced numbers.** Numbers come from pure code.
   Unimplemented sources/brokers expose the interface and report **unavailable**.
   No silent fallbacks; no interpolation that invents data points.
3. **Research discipline (house law).** Pass/fail bars live in a `params.py`
   committed BEFORE the first run and are never moved after results. Registered
   `params.py` files stay byte-identical after registration. The trial ledger
   (`results/test_ledger.json`) increments at registration; a GO needs DSR >= 0.95
   (`docs/research/dsr-rule.md`). Stopping rules are binding: on a FAIL, report
   the pre-declared tables and stop — no sweeps, no re-runs. Every reported
   number traces to a committed `results/*.json` with a reproduce command.
   Prior log sections are never edited to fit later results (dated addenda only).
4. **Native floats / JSON-safe state.** Everything written to graph state must be
   a native Python float (numpy scalars break the Redis checkpoint serializer);
   undefined → `None`, never NaN/inf.
5. **DI everywhere.** Pass deps in; the only hidden state is documented singletons
   (`get_settings`, `get_risk_limits`, `get_broker`, `get_journal`,
   `get_feature_registry`, `get_market_data_service`, `get_control_channel`).
6. **Config through `config/settings.py`.** Add a typed field; don't scatter
   `os.getenv` (exception: `analytics/metrics.py` reads env directly so tests can
   toggle `ANALYTICS_MIN_OBS` at runtime).
7. **`git mv` for moves** (preserve history); update imports; keep blast radius
   small. One logical change per commit, conventional messages, ASCII only in
   files and commit messages.

## Workflow

- `make test` (offline pytest; `tests/live/` excluded) — must pass.
- `make lint` (ruff) — must pass. `make format` applies ruff --fix + black (pinned).
- Add tests for new logic; inject synthetic data/fakes (no network).
- Never commit `.env`, `venv/`, `*.db`, root `*.json`/`*.png` run outputs
  (file them under `archive/run-artifacts/`).
- Rebuild report artifacts from `results/*.json` only:
  `python scripts/make_report_figures.py` (`--tables`, `--showcase`) and
  `bash scripts/render_report.sh` (PDF).

## The "everything is a registered provider/adapter" principle

Data providers, feature providers, brokers, agents, and the operator channel
each = interface + registry + config selection. Extending the platform =
implement + register + set an env flag. Recipes:
[docs/platform/cookbooks.md](docs/platform/cookbooks.md).

## Map

| Area | Start here |
|------|-----------|
| Pipeline / state | `graph/pipeline.py`, `graph/nodes.py`, `graph/state.py` |
| Live strategies | LIVE book = GP quality factor `strategies/gp_live.py` (paper forward-test of the FROZEN qualfactor factor -- family test #12 / log section 15; `live_strategies=["gp"]`). Preserved but gated off: `strategies/{pairs_trading,pead_strategy,macro_regime}.py` |
| AI reasoning | `ai/features.py`, `ai/providers/`, `agents/portfolio_agent.py` |
| Risk | `risk/rule_engine.py`, `risk/config.py` |
| Operator control | `control/` (ControlChannel, kill switch, health), `connectors/telegram_connector.py` |
| Data | `connectors/market_data.py`, `connectors/{polygon,eodhd,fred}_connector.py`, `connectors/cache.py` |
| Brokers | `connectors/brokers/` |
| Execution mode | `execution/mode.py` (configurable execution: `market_on_open` default / `midday_market` / `market_on_close`; deferred in-session submission for the latter two) |
| Analytics | `analytics/{trade_journal,metrics,performance}.py` |
| Research harnesses (offline) | GP / PIT fundamentals: `qualfactor/` + `fundpanel/`. Profitability/investment: `cashprof/` (CbOP/OP/investment). Microstructure + execution: `microlite/` (microstructure-lite) + `execwindow/` (intraday execution-window profile). Earnings surprise: `surprise/` (SUGP). Fill-cost / reference prices: `diag/`. Earlier: `backtest/` (pairs), `statarb/`, `peadbt/`, `lowbeta/` (H1), `resmom/` (H2), `lowvol/` (C1), `peadmc/` (C2) -- see the strategy register in `docs/README.md` |
| PIT universe / stats | `pituniverse/` (episode-keyed membership), `stats/` (deflated Sharpe), `statarb/panel_validation.py` |
| Evidence | `results/` (committed JSONs + `results/README.md` reproduce commands) |
| Config / logging | `config/settings.py`, `config/logging_setup.py` |
| Entrypoint | `scheduler.py` (`make run`) |
