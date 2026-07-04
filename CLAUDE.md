# CLAUDE.md — agent context

Context for AI agents working on this repo. Read this + [ARCHITECTURE.md](ARCHITECTURE.md)
before changing code. For the research program's state, read
[docs/research/RESEARCH_SUMMARY.md](docs/research/RESEARCH_SUMMARY.md) first.

## What this is

Two halves, firewalled from each other:

1. **A paper-first systematic trading platform**: pure-quant strategies → LLM
   reasoning over a precomputed `FeatureSet` → hard rule-based risk → human
   Telegram gate (ControlChannel) → pluggable broker → trade journal + daily
   report. LangGraph drives the pipeline; Redis Stack checkpoints it.
2. **A pre-registered edge-research program** (offline harnesses, never imported
   by the scheduler): 11 completed family tests, zero all-weather deployable
   survivors. Canonical record: `docs/research/edge-research-log.md` (sections
   1-14); thesis report: `docs/research/PROJECT_REPORT.md`. No autonomous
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
| Live strategies | `strategies/{pairs_trading,pead_strategy,macro_regime}.py` |
| AI reasoning | `ai/features.py`, `ai/providers/`, `agents/portfolio_agent.py` |
| Risk | `risk/rule_engine.py`, `risk/config.py` |
| Operator control | `control/` (ControlChannel, kill switch, health), `connectors/telegram_connector.py` |
| Data | `connectors/market_data.py`, `connectors/{polygon,eodhd,fred}_connector.py`, `connectors/cache.py` |
| Brokers | `connectors/brokers/` |
| Analytics | `analytics/{trade_journal,metrics,performance}.py` |
| Research harnesses (offline) | `backtest/` (pairs), `statarb/`, `peadbt/`, `lowbeta/` (H1), `resmom/` (H2), `lowvol/` (C1), `peadmc/` (C2) — see the strategy register in `docs/README.md` |
| PIT universe / stats | `pituniverse/` (episode-keyed membership), `stats/` (deflated Sharpe), `statarb/panel_validation.py` |
| Evidence | `results/` (committed JSONs + `results/README.md` reproduce commands) |
| Config / logging | `config/settings.py`, `config/logging_setup.py` |
| Entrypoint | `scheduler.py` (`make run`) |
