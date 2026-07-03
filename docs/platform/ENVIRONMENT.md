# Environment reference

All tunables are typed in `config/settings.py` (pydantic-settings) and read from
the environment (populated from `.env` via python-dotenv). Defaults match the
values shown; an invalid value fails fast at startup. `.env.example` is the
copy-paste template. Secrets are never committed.

## Credentials / services

| Var | Purpose |
|-----|---------|
| `REDIS_URL` | Redis Stack URL for the LangGraph checkpointer (RediSearch required) |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | broker credentials |
| `ALPACA_PAPER` | `true` = paper, `false` = live |
| `BROKER` | active broker adapter: `alpaca` (default), `ibkr` (stub) |
| `ALPACA_PORTFOLIO_PERIOD`, `ALPACA_PORTFOLIO_TIMEFRAME` | equity-curve window from Alpaca's portfolio-history endpoint (default `1M` / `1D`) |
| `DEEPSEEK_API_KEY` | LLM API (research/portfolio/compliance/explainer) |
| `ANTHROPIC_API_KEY` | optional LLM fallback |
| `POLYGON_API_KEY` | prices + news |
| `EODHD_API_KEY` | earnings calendar + fundamentals |
| `FRED_API_KEY` | macro series (VIX, yield curve, PMI proxy) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | approval gate + notifications |
| Local model URLs | `FINBERT_URL`, `EMBEDDING_URL`, `RESEARCH_AGENT_URL`, `QUANT_AGENT_URL` |

## Logging

| Var | Default | Purpose |
|-----|---------|---------|
| `LOG_LEVEL` | `INFO` | DEBUG/INFO/WARNING/ERROR |
| `LOG_JSON` | `false` | JSON-lines output for shippers |
| `LOG_FILE` | (unset) | path → also write a rotating file log |
| `LOG_MAX_BYTES` | `10485760` | rotating file size |
| `LOG_BACKUP_COUNT` | `5` | rotated files kept |

## Market-data layer

| Var | Default | Purpose |
|-----|---------|---------|
| `MARKETDATA_TTL_CLOSES_SEC` | `300` | cache TTL: price history |
| `MARKETDATA_TTL_NEWS_SEC` | `300` | cache TTL: news |
| `MARKETDATA_TTL_EARNINGS_SEC` | `3600` | cache TTL: earnings calendar |
| `MARKETDATA_TTL_FRED_SEC` | `3600` | cache TTL: macro series |
| `MARKETDATA_TTL_FUNDAMENTALS_SEC` | `86400` | cache TTL: fundamentals |
| `MARKETDATA_RATE_WINDOW_SEC` | `60` | rate-limit window |
| `MARKETDATA_RATE_POLYGON_PER_WINDOW` | `5` | Polygon calls/window |
| `MARKETDATA_RATE_EODHD_PER_WINDOW` | `20` | EODHD calls/window |
| `MARKETDATA_RATE_FRED_PER_WINDOW` | `120` | FRED calls/window |

## Risk

| Var | Default | Purpose |
|-----|---------|---------|
| `RISK_GROSS_EXPOSURE_LIMIT` | `1.50` | gross / capital |
| `RISK_NET_EXPOSURE_LIMIT` | `1.00` | \|long−short\| / capital |
| `RISK_SINGLE_POSITION_LIMIT` | `0.10` | per position / capital |
| `RISK_MAX_POSITIONS_PER_STRATEGY` | `3` | a two-leg pair counts as one |
| `RISK_VAR_LIMIT_PCT` | `0.02` | max portfolio risk: 1-day 95% VaR / capital |
| `RISK_VOLATILITY_LOOKBACK` | `20` | (reserved) |
| `RISK_RETURNS_LOOKBACK` | `252` | days of closes for covariance VaR + drawdown |
| `RISK_RETURNS_MIN_OBS` | `30` | min return obs before using history |
| `RISK_MAX_DRAWDOWN_LIMIT` | `0.25` | realized max drawdown / capital |
| `RISK_SECTOR_NET_EXPOSURE_LIMIT` | `0.40` | net directional exposure per sector |
| `RISK_PAIR_TOTAL_EXPOSURE_LIMIT` | `0.80` | total gross to pairs / capital |
| `RISK_MAX_PAIR_GROSS` | `0.25` | gross of any single pair / capital |
| `RISK_CORRELATION_LIMIT` | `0.80` | max \|corr\| between distinct positions |
| `RISK_CORRELATION_LOOKBACK` | `60` | days (aligned with pairs lookback → cache hits) |
| `RISK_CORRELATION_ENABLED` | `true` | enable the correlation check (Polygon only) |
| `RISK_INTRADAY_LOSS_LIMIT` | `0.03` | live: session drawdown → flatten/alert |
| `RISK_SINGLE_POSITION_STOP` | `0.08` | live: per-name adverse move → close |
| `RISK_LIQUIDATE_ON_BREACH` | `false` | live: flatten everything on breach |

## Strategy (pairs / PEAD)

| Var | Default | Purpose |
|-----|---------|---------|
| `PAIRS_FORMATION_DAYS` | `252` | cointegration / hedge-ratio window (~1y) |
| `PAIRS_ZSCORE_DAYS` | `60` | trailing window for the spread z-score |
| `PAIRS_MIN_OBSERVATIONS` | `200` | min usable history (else surfaced loudly) |
| `PAIRS_Z_ENTRY` | `2.0` | open a pair when \|z\| > this |
| `PAIRS_Z_EXIT` | `0.5` | **exit**: close both legs when \|z\| ≤ this (mean reversion) |
| `PEAD_MAX_HOLD_DAYS` | `10` | **exit**: force-close a PEAD name after N trading days |
| `PEAD_MAX_ABS_SURPRISE` | `1.0` | skip \|EPS surprise\| above this (data artifacts, e.g. ±100% placeholders) |

The two **exit** knobs drive `risk/position_manager.py` (see
[risk-management.md](risk-management.md#automatic-position-exits)).

## Status command

| Var | Default | Purpose |
|-----|---------|---------|
| `STATUS_STARTING_EQUITY_USD` | `100000.0` | baseline equity for the `/status` total-return figure (paper account's starting value) |

## Analytics

| Var | Default | Purpose |
|-----|---------|---------|
| `ANALYTICS_DB_PATH` | `./analytics/trades.db` | SQLite trade journal |
| `ANALYTICS_RF_ANNUAL` | `0.0` | annual risk-free (rf_daily = /252) |
| `ANALYTICS_MIN_OBS` | `20` | min daily obs for ratio metrics |
| `ANALYTICS_BENCHMARK` | `SPY` | benchmark symbol |

## AI feature providers

| Var | Default | Source |
|-----|---------|--------|
| `FEATURE_SENTIMENT_ENABLED` | `false` | Polygon news → LLM sentiment classifier (live; gated off) |
| `FEATURE_OPTIONS_ENABLED` | `false` | Polygon/EODHD options (inert) |
| `FEATURE_INSIDER_ENABLED` | `false` | SEC Form 4 / EODHD insider (inert) |

> `sentiment` is implemented; `options`/`insider` flags are placeholders whose
> providers stay unavailable (no fabrication) until their backends exist. Every
> provider is unavailable until its flag is `true`.

### Sentiment scorer (news → `[-1, +1]`)

Feeds both the `sentiment` FeatureSet block and PEAD's `sentiment_score` from one
classifier. Inert (returns `None`) until `FEATURE_SENTIMENT_ENABLED=true`.

| Var | Default | Description |
|-----|---------|-------------|
| `SENTIMENT_BACKEND` | `llm` | `llm` (DeepSeek strict-JSON, implemented) \| `finbert` (legacy `FINBERT_URL` transcript path) |
| `SENTIMENT_MAX_HEADLINES` | `10` | headlines per ticker sent to the scorer |
| `SENTIMENT_LOOKBACK_DAYS` | `3` | recency window (informational) |
| `SENTIMENT_MIN_HEADLINES` | `1` | below this → score `None` (insufficient) |
