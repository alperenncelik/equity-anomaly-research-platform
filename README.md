# AI-Powered Hedge Fund

A systematic, paper-first quantitative trading platform: deterministic quant
strategies feed an LLM **reasoning** layer (which selects/justifies but never
invents numbers), a hard **risk** engine validates every proposal, a human
approves via Telegram, and orders route through a pluggable **broker**. Every
fill is journaled and performance is reported daily.

> Status: paper-trading / research. Live trading requires real credentials, a
> market session, and the runbook below. Nothing here is investment advice.

---

## Overview

```
research → strategies → portfolio → risk → human-gate [interrupt] → execute
 (LLM)     (pure quant)   (LLM+det)  (rules)   (Telegram ✅/❌)      (broker)
```

- **Strategies (pure Python, no LLM):** statistical-arbitrage pairs trading
  (cointegration + hedge ratio), PEAD (earnings + revenue surprise + fundamental
  filters), macro-regime overlay.
- **AI layer (reasoning, not computation):** agents consume a typed, precomputed
  `FeatureSet`; figures are authoritative. Pairs are sized deterministically;
  PEAD sizing is LLM-reasoned within hard caps with a deterministic fallback.
- **Risk (hard rules, no LLM):** covariance VaR (EWMA + Ledoit-Wolf), realized
  max-drawdown, gross/net/sector/pair exposure, correlation concentration.
- **Execution:** broker abstraction (`alpaca` default, `ibkr` stub) behind one
  interface; human approval gate; append-only SQLite trade journal.
- **Analytics:** FIFO round-trip P&L, performance metrics, SPY benchmark
  comparison, strategy attribution, daily Telegram report.

See **[ARCHITECTURE.md](ARCHITECTURE.md)** for the full picture.

---

## Quickstart (API-only, paper)

```bash
# 1. Install
python -m venv venv && source venv/bin/activate
make install-dev                       # runtime + dev deps

# 2. Configure
cp .env.example .env                    # then fill in keys (see docs/ENVIRONMENT.md)

# 3. Redis Stack (the checkpointer needs RediSearch, not plain Redis)
docker run -d -p 6379:6379 --name hedge-redis redis/redis-stack-server:latest

# 4. Verify
make test                               # offline suite (no network)
make test-live                          # optional: real connectivity check

# 5. Run
make run                                # starts the scheduler (entrypoint)
```

Common tasks: `make lint`, `make format`, `make test`, `make run` (see `make help`).

---

## Architecture (at a glance)

```
            ┌──────────────────── scheduler.py (APScheduler) ────────────────────┐
            │  06:00 pipeline → 08:30 approval → 12:00 review → 15:30 close+report │
            │  + live risk monitor (60s)                                          │
            └─────────────────────────────────────────────────────────────────────┘
                         │
   graph/ (LangGraph) ── research ─ strategies ─ portfolio ─ risk ─ [human gate] ─ execute
                              │          │            │         │                      │
   ai/ (FeatureSet) ─────────┘          │            │         │                      │
   strategies/ (pure quant) ────────────┘            │         │                      │
   agents/ (LLM reasoning) ──────────────────────────┘         │                      │
   risk/ (rules + config) ─────────────────────────────────────┘                      │
   connectors/brokers/ (Broker iface) ─────────────────────────────────────────────────┘
   connectors/market_data (cache+rate-limit) · analytics/ (journal+metrics) · config/
```

Everything pluggable is a **registered provider/adapter** selected by config:
data providers, feature providers, brokers, agents. Adding one = implement the
interface + register + set an env flag. See **[docs/cookbooks.md](docs/cookbooks.md)**.

---

## Paper → live runbook

1. **Stay on paper first.** `ALPACA_PAPER=true`, `BROKER=alpaca`. Run for several
   sessions; confirm the daily report and the trade journal look right.
2. **Tighten risk** in `.env` (see [docs/risk-management.md](docs/risk-management.md)):
   gross/net/sector/pair caps, VaR limit, max drawdown, intraday stops.
3. **Dry-run the gate.** Confirm the 08:30 Telegram approval and ✅/❌ resume work
   end-to-end; an unapproved run must NOT execute.
4. **Go live deliberately.** Set `ALPACA_PAPER=false` with live keys. Start with
   small caps. Keep intraday limits conservative.
5. **Monitor.** Watch logs (`LOG_JSON=true` for shippers), the live risk monitor
   alerts, and the daily performance report.

## Telegram commands

- **✅ / ❌** approval buttons resume / cancel the day's run at the human gate.
- **`/why`** — per-position rationale for today's brief: real figures (from
  graph state) + a one-sentence LLM explanation each (see
  [docs/ai-layer.md](docs/ai-layer.md#why-command-telegram)).
- **`/status`** — on-demand LIVE portfolio snapshot pulled straight from the
  broker (equity, total/daily return in %+$, per-position since-entry & today
  P&L). Independent of the scheduled jobs; reflects "right now".

## Safety notes

- The risk engine is the backstop and runs on **rules, not the LLM**; the LLM
  only explains violations. Execution is **human-gated**.
- The AI layer never produces numbers used for sizing/risk — it reasons over
  precomputed features. Unimplemented data sources report **unavailable**; they
  never fabricate values.
- Secrets live only in `.env` (gitignored). Logs redact api keys/tokens.
- `make test` is offline and deterministic; the live suite is opt-in and sends a
  real Telegram message.

---

## Repository layout

| Path | What |
|------|------|
| `graph/` | LangGraph pipeline (state, nodes, topology) |
| `strategies/` | pure-quant signals (pairs, pead, macro) |
| `ai/` | FeatureSet + feature provider registry (reasoning inputs) |
| `agents/` | LLM agents (research, portfolio, compliance) |
| `risk/` | rule engine, limits config, live monitor, sectors, sizing |
| `connectors/` | market data (cache/rate-limit), brokers, telegram, order builder |
| `analytics/` | trade journal, metrics, performance report |
| `config/` | unified settings + logging setup |
| `ml/` | offline ML meta-labeling track (shadow mode; never imported live) |
| `backtest/` | offline point-in-time pairs backtester (dev-only) |
| `peadbt/` | offline PEAD event backtests + walk-forward (dev-only) |
| `statarb/` | offline PCA stat-arb backtests + walk-forward (dev-only) |
| `scripts/` | standalone operational/diagnostic + backtest entrypoints ([index](scripts/README.md)) |
| `results/` | committed evidence JSONs for the research program ([index](results/README.md)) |
| `data/` | committed backtest universes; local price/earnings caches (gitignored) |
| `tests/` | offline suites (`tests/live/` = network suites, excluded from CI) |
| `docs/` | documentation ([index](docs/README.md)); `docs/archive/` = historical notes |
| `archive/` | archived local material, e.g. raw backtest run outputs (gitignored) |

## Research program (edge search, concluded)

A four-strategy pre-registered edge search (2022-01 → 2026-06) was run on this
platform: pairs mean-reversion, PCA residual stat-arb, PEAD long, PEAD short.
Method: pre-registered pass/fail bars, walk-forward with no look-ahead, net of
costs, no fabricated numbers, every figure traceable to a committed JSON.

- **[docs/RESEARCH_SUMMARY.md](docs/RESEARCH_SUMMARY.md)** — the one-page verdict
- [docs/edge-research-log.md](docs/edge-research-log.md) — the full narrative (§1–§7)
- [results/](results/README.md) — evidence artifacts + exact reproduce commands
- [docs/hypothesis-proposals-2026-07.md](docs/hypothesis-proposals-2026-07.md) — next-hypothesis pre-registration memo
- **[docs/PROJECT_REPORT.md](docs/PROJECT_REPORT.md)** -- end-of-phase thesis report: all 11 pre-registered family tests (sections 1-14), zero all-weather deployable survivors, the three failure archetypes, and the measured cost frontier
- [Interactive results gallery](docs/showcase/index.html) -- self-contained 3D showcase of every family's result (presentation supplement; canonical record is the log)

## Documentation

**[docs/README.md](docs/README.md) — full documentation index.** Highlights:

- [ARCHITECTURE.md](ARCHITECTURE.md) — components, data flow, design principles
- [CONTRIBUTING.md](CONTRIBUTING.md) — dev workflow, testing, conventions
- [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) — complete env-var reference
- [docs/cookbooks.md](docs/cookbooks.md) — add a data provider / broker / feature / agent
- [docs/backtest.md](docs/backtest.md) — the offline point-in-time backtester
- [docs/parameter_rationale.md](docs/parameter_rationale.md) — why the live parameters are what they are
- [docs/pead-data-quality.md](docs/pead-data-quality.md) — PEAD earnings data-quality rules
- ML track: [phase-0 brief](docs/ml-phase0-brief.md) · [capture](docs/ml-capture.md) ·
  [phase 1](docs/ml-phase1.md) · [phase 2](docs/ml-phase2.md)
- Subsystems: [data](docs/data-layer.md) · [risk](docs/risk-management.md) ·
  [analytics](docs/analytics.md) · [ai](docs/ai-layer.md) · [brokers](docs/brokers.md)

## Dependency note

`alpaca-trade-api` (legacy) pins `websockets<11`, which breaks LangGraph. This
project uses `alpaca-py`; `websockets` is pinned to `>=14,<16` to satisfy both
`langgraph-sdk` and `alpaca-py`.
