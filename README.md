# AI-Powered Hedge Fund — Project Structure

```
hedge_fund/
├── .env.example              # API keys template
├── requirements.txt
├── scheduler.py              # Entry point — APScheduler + live risk loop
│
├── graph/
│   ├── state.py              # HedgeFundState TypedDict + sub-types
│   ├── pipeline.py           # LangGraph graph definition
│   └── nodes.py              # One function per node
│
├── strategies/               # Pure Python — NO LLM
│   ├── pairs_trading.py      # Engle-Granger + Kalman
│   ├── pead_strategy.py      # Earnings surprise + FinBERT
│   └── macro_regime.py       # VIX + yield curve + PMI → regime
│
├── agents/                   # LLM wrappers (DeepSeek API / local Spark)
│   ├── llm_client.py         # Shared OpenAI-compatible client + backend registry
│   ├── research_agent.py     # Qwen 72B / DeepSeek → market briefing
│   ├── portfolio_agent.py    # DeepSeek R1 671B → position sizing (+ fallback)
│   └── compliance_agent.py   # Qwen 72B → pre-trade check
│
├── connectors/               # External services
│   ├── alpaca_connector.py   # Broker (alpaca-py) — paper + live
│   ├── telegram_connector.py # Human gate + notifications
│   ├── polygon_connector.py  # Market data (prices + news)
│   └── order_builder.py      # PortfolioSignal → Order (size → shares)
│
└── risk/
    ├── rule_engine.py        # Hard limits — NO LLM
    ├── explainer.py          # R1 Distill 14B → explain violations (explain only)
    └── live_monitor.py       # Async 60s loop, drawdown + stop-loss
```

## Quick start (API-only mode, no Spark hardware)

```bash
# 1. Clone + install
pip install -r requirements.txt

# 2. Config
cp .env.example .env
# Fill in: DEEPSEEK_API_KEY, ALPACA_API_KEY+SECRET, POLYGON_API_KEY,
#          FRED_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

# 3. Start Redis Stack (RediSearch is required by the checkpointer)
docker run -d -p 6379:6379 --name hedge-redis redis/redis-stack-server:latest

# 4. Run
python scheduler.py
```

## What's implemented

All modules are written and import cleanly. Logic verified with offline tests
(macro classification, risk engine pass/fail, portfolio fallback + JSON parse,
compliance guards, and a full graph topology test covering interrupt → approve →
execute and the rejection path).

- ✅ State schema (all TypedDicts)
- ✅ Graph topology (all edges + conditional routing) — tested end to end
- ✅ Redis checkpoint (crash recovery) — requires Redis **Stack**, not plain Redis
- ✅ Human gate (interrupt_before + Telegram callbacks) — tested
- ✅ APScheduler (06:00 / 08:30 / 12:00 / 15:30) + Telegram bot polling + session reset
- ✅ Risk rule engine (VaR + gross exposure + per-position + per-strategy limits)
- ✅ Live risk monitor (intraday drawdown + per-position stop-loss, 60s loop)
- ✅ Macro regime classification (FRED API)
- ✅ Pairs trading (Engle-Granger + Kalman z-score, wired to Polygon)
- ✅ PEAD (EODHD earnings calendar + FinBERT sentiment)
- ✅ Research / Portfolio / Compliance agents (DeepSeek API, swap to local Spark via env)
- ✅ Portfolio agent with deterministic equal-weight fallback on LLM failure
- ✅ Alpaca connector (alpaca-py — the current SDK; legacy alpaca-trade-api removed)

## What still needs real-world wiring before live use

These work in code but need live credentials + a market session to validate:

1. Earnings call transcript fetch for FinBERT (`pead_strategy` currently passes
   an empty snippet — sentiment defaults to 0 until a transcript source is added)
2. VaR uses fixed per-strategy vol assumptions — swap for realized vol from
   TimescaleDB / Polygon history once price storage is running
3. First full paper-trading session to confirm Alpaca order round-trip + fills
4. Local Spark endpoints (Qwen / R1) — currently all LLM calls route to DeepSeek;
   flip the `*_BACKEND` constants when the hardware is online

## Dependency note

`alpaca-trade-api` (legacy) pins `websockets<11`, which breaks LangGraph. This
project uses `alpaca-py` instead. `websockets` is pinned to `>=14,<16` to satisfy
both `langgraph-sdk` and `alpaca-py`.
