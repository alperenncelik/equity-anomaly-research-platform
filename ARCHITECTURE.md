# Architecture

## Design principles

1. **Deterministic core, reasoning at the edge.** All numbers (signals, sizing
   for pairs, risk metrics) are computed by pure code. The LLM only *reasons*
   over a precomputed `FeatureSet` — selecting/justifying within hard caps — and
   *explains* risk violations. It never produces a number used for sizing or risk.
2. **Everything pluggable is a registered provider/adapter.** Data providers,
   feature providers, brokers, and agents each sit behind an interface + registry
   and are selected by config. Adding an integration = implement + register +
   set an env flag (see `docs/platform/cookbooks.md`).
3. **No fabrication.** Unimplemented sources expose the interface and report
   *unavailable*; they never return fake values.
4. **JSON / checkpoint safe.** Every value written to graph state is a native
   Python float (numpy scalars break the Redis checkpoint serializer); undefined
   metrics are `None`, never NaN/inf.
5. **Additive evolution.** New capabilities are new modules/adapters; existing
   behavior and tests are preserved.

## Pipeline (graph/)

LangGraph state machine, checkpointed to Redis Stack, with a human interrupt:

```
research_node → strategies_node → portfolio_node → risk_node
   → (risk passed?) → human_gate_node [INTERRUPT] → (approved?) → execute_node
   else → END                                      else → END
```

- **research_node** → `agents/research_agent` (LLM briefing; reasons over a
  FeatureSet when one is available).
- **strategies_node** → `strategies/` pure quant (pairs, pead, macro), all fed by
  one injected `MarketDataService`.
- **portfolio_node** → `agents/portfolio_agent`: deterministic two-leg pair
  sizing + LLM-reasoned PEAD sizing within caps (deterministic fallback).
- **risk_node** → `risk/rule_engine` (hard rules; LLM only explains breaches).
- **human_gate_node** → operator approval via the transport-agnostic
  `ControlChannel` (`control/channel.py`; Telegram is the default transport:
  ✅/❌ buttons, per-position approve/reject, /halt kill switch); the graph
  pauses here.
- **execute_node** → compliance check → `connectors/order_builder` → `get_broker()`
  → trade journal.

State schema: `graph/state.py` (TypedDicts). Topology: `graph/pipeline.py`.

## Subsystems

| Subsystem | Module | Doc |
|-----------|--------|-----|
| Data layer (cache, rate-limit, providers) | `connectors/market_data.py`, `connectors/{polygon,eodhd,fred}_connector.py`, `connectors/cache.py`, `connectors/rate_limiter.py` | [data](docs/platform/data-layer.md) |
| Strategies | `strategies/` | see code docstrings |
| AI reasoning layer | `ai/features.py`, `ai/providers/` | [ai](docs/platform/ai-layer.md) |
| Agents | `agents/` | — |
| Risk | `risk/rule_engine.py`, `risk/config.py`, `risk/{sectors,sizing,live_monitor}.py` | [risk](docs/platform/risk-management.md) |
| Brokers | `connectors/brokers/` | [brokers](docs/platform/brokers.md) |
| Analytics | `analytics/` | [analytics](docs/platform/analytics.md) |
| Operator control | `control/` (ControlChannel, kill switch, health), `connectors/telegram_connector.py` | see code docstrings |
| Backtest (offline, dev-only) | `backtest/`, `scripts/backtest_pairs.py` | [backtest](docs/platform/backtest.md) |
| Research harnesses (offline, dev-only) | `statarb/`, `peadbt/`, `lowbeta/`, `resmom/`, `lowvol/`, `peadmc/`, `pituniverse/`, `stats/` | [strategy register](docs/README.md), [research docs](docs/research/) |
| Config & logging | `config/settings.py`, `config/logging_setup.py` | [env](docs/platform/ENVIRONMENT.md) |

## Data flow (one trading day)

1. **06:00** scheduler pulls equity from the broker, runs the graph to the human
   gate, checkpoints to Redis.
2. **08:30** scheduler reads the checkpoint and sends the briefing + risk summary
   + ✅/❌ to Telegram.
3. Trader taps a button → bot calls `graph.update_state(approved=...)` → graph
   resumes from the gate.
4. **execute_node** submits via the broker and records each order in the journal.
5. **15:30** scheduler snapshots equity and sends the daily performance report.
6. **Every 60s** (market hours) the live risk monitor checks intraday drawdown
   and per-position stops.

## Repository layout & a deliberate non-move

Grouped, low-risk: `tests/` (with `tests/live/` excluded from CI), `docs/`, and
`scripts/` (standalone operational tools like `diagnose_eodhd.py`). Core packages
(`graph/`, `strategies/`, `ai/`, `agents/`, `risk/`, `connectors/`, `analytics/`,
`config/`) are intentionally left in place to keep the blast radius small.

**`scheduler.py` stays at the repo root by design.** It is the entrypoint and
relies on absolute imports (`import graph`, `import connectors`, …) that resolve
when run from the root. Moving it under `entrypoints/` would break those imports
unless run as a module. The conservative, future-proof path (not done here to
avoid churn) is to package the app and expose a console entrypoint or run via
`python -m hedge_fund.scheduler`; until then, `make run` (= `python scheduler.py`)
is the supported entrypoint.

## Dependency injection

- `MarketDataService` is injected into strategies (param with shared-singleton
  default); providers are injected into the service.
- `get_broker()`, `get_risk_limits()`, `get_settings()`, `get_journal()`,
  `get_feature_registry()` are documented singletons resolved from config.
- Tests inject fakes (fake market data, counting brokers/providers, temp journal
  DBs) — no network, fully deterministic.
