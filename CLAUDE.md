# CLAUDE.md — agent context

Context for AI agents working on this repo. Read this + [ARCHITECTURE.md](ARCHITECTURE.md)
before changing code.

## What this is

A paper-first systematic trading platform: pure-quant strategies → LLM reasoning
over a precomputed `FeatureSet` → hard rule-based risk → human Telegram gate →
pluggable broker → trade journal + daily performance report. LangGraph drives the
pipeline; Redis Stack checkpoints it.

## Non-negotiable rules

1. **Additive, not rewrites.** New interfaces/adapters; preserve behavior; keep
   all existing tests green; the offline pipeline (`tests/test_pipeline_offline.py`)
   must stay PASS. Do not change pipeline topology or strategy *ideas*.
2. **No fabricated data / LLM-produced numbers.** Numbers come from pure code.
   Unimplemented sources/brokers expose the interface and report **unavailable**.
3. **Native floats / JSON-safe state.** Everything written to graph state must be
   a native Python float (numpy scalars break the Redis checkpoint serializer);
   undefined → `None`, never NaN/inf.
4. **DI everywhere.** Pass deps in; the only hidden state is documented singletons
   (`get_settings`, `get_risk_limits`, `get_broker`, `get_journal`,
   `get_feature_registry`, `get_market_data_service`).
5. **Config through `config/settings.py`.** Add a typed field; don't scatter
   `os.getenv` (exception: `analytics/metrics.py` reads env directly so tests can
   toggle `ANALYTICS_MIN_OBS` at runtime).
6. **`git mv` for moves** (preserve history); update imports; keep blast radius small.
7. **One logical change per commit**, conventional commit messages.

## Workflow

- `make test` (offline pytest; `tests/live/` excluded) — must pass.
- `make lint` (ruff) — must pass. `make format` applies ruff --fix + black.
- Add tests for new logic; inject synthetic data/fakes (no network).
- Never commit `.env`, `venv/`, `*.db` (gitignored; CI/pre-commit guard too).

## The "everything is a registered provider/adapter" principle

Data providers, feature providers, brokers, and agents each = interface + registry
+ config selection. Extending the platform = implement + register + set an env
flag. Recipes: [docs/platform/cookbooks.md](docs/platform/cookbooks.md).

## Map

| Area | Start here |
|------|-----------|
| Pipeline / state | `graph/pipeline.py`, `graph/nodes.py`, `graph/state.py` |
| Strategies | `strategies/{pairs_trading,pead_strategy,macro_regime}.py` |
| AI reasoning | `ai/features.py`, `ai/providers/`, `agents/portfolio_agent.py` |
| Risk | `risk/rule_engine.py`, `risk/config.py` |
| Data | `connectors/market_data.py`, `connectors/cache.py`, `connectors/rate_limiter.py` |
| Brokers | `connectors/brokers/` |
| Analytics | `analytics/{trade_journal,metrics,performance}.py` |
| Config / logging | `config/settings.py`, `config/logging_setup.py` |
| Entrypoint | `scheduler.py` (`make run`) |
