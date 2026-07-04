# AI reasoning layer

The AI layer reasons over a **precomputed, authoritative** `FeatureSet`. It
selects/justifies within hard caps and never computes or invents numbers used for
sizing or risk.

## FeatureSet (`ai/features.py`)

A typed, namespaced structure assembled by a pure builder from already-computed
outputs:

- Required namespaces: `technical` (pairs), `event` (pead), `fundamental`,
  `macro`, `risk`.
- Optional slots: `sentiment`, `options`, `insider` — `None` until a provider
  supplies them.

`build_feature_set(...)` coerces everything to native floats / JSON-safe values;
absent inputs become empty blocks or `None` (never fabricated). `to_dict()`,
`available_blocks()`, `unavailable_blocks()` support prompts and serialization.

## Feature provider registry (`ai/providers/`)

`FeatureProvider` Protocol: `name`, `slot`, `available()`, `features_for(ctx)`.
The registry aggregates **only** providers that are available and yield a
non-None block; unavailable/broken providers and absent blocks are omitted.

`sentiment` is **live** (gated off by default); `options` and `insider` stay
**inert** — `available()` returns False and `features_for()` raises rather than
fabricate, until a real backend + `FEATURE_*_ENABLED` flag exist. Each documents
its intended source.

### Sentiment provider (`ai/providers/sentiment.py`)

Activates the `sentiment` slot. For each ticker in the context (explicit
`ctx["tickers"]`, else derived from the PEAD tickers and pair legs already in
state), it fetches recent news (`MarketDataService.get_news` — cached Polygon)
and scores it via the shared classifier `ai.news_sentiment.score_news`, returning
`{ticker: score in [-1, +1] | None}`. `available()` requires
`FEATURE_SENTIMENT_ENABLED=true` **and** a backend it implements (`llm`).

The scorer is **pluggable** (`SENTIMENT_BACKEND`):

- `llm` (default, implemented): one low-temperature, strict-JSON
  `deepseek-chat` call over the headlines (`agents/llm_client.chat`). It is
  defensive — too few headlines, a parse failure, a non-finite value, or a
  backend error all return `None` (never fabricates, never raises into callers),
  and the score is clamped to `[-1, +1]` as a native float.
- `finbert` (legacy seam, not yet a provider): the local FinBERT endpoint
  (`FINBERT_URL`) on a transcript snippet, reachable today only via PEAD's
  `_get_sentiment`. Left as the adapter point for a future self-hosted backend.

The **same** scorer/backend switch feeds `strategies/pead_strategy._get_sentiment`,
so PEAD's `sentiment_score` and the FeatureSet `sentiment` block come from one
source of truth. Sentiment is a feature agents reason over — unavailable → `None`,
never `0`, and it is never used directly for sizing or risk.

Settings (see `config/settings.py` → `settings.sentiment`): `SENTIMENT_BACKEND`,
`SENTIMENT_MAX_HEADLINES`, `SENTIMENT_LOOKBACK_DAYS`, `SENTIMENT_MIN_HEADLINES`.
The whole layer is inert (PEAD `sentiment_score` stays `None`; the provider is
omitted from `aggregate`) until `FEATURE_SENTIMENT_ENABLED=true`.

## Agents

- `agents/portfolio_agent` assembles the FeatureSet (+ available optional blocks)
  and the PEAD prompt frames figures as precomputed/authoritative: select & size
  within caps, name unavailable blocks. Pairs are sized deterministically; PEAD
  falls back to equal-weight if the LLM response is unusable; the risk engine
  re-validates everything.
- `agents/research_agent` accepts an optional FeatureSet with the same framing
  (None at the research stage; topology unchanged).

To add a provider or agent, see [cookbooks](cookbooks.md#add-a-feature-provider-or-agent).

## `/why` command (Telegram)

Typing **`/why`** to the bot replies with a per-position rationale for the most
recent brief (today's Redis checkpoint, `run-<date>`):

- The **figures are printed by code** (deterministic, from graph state): pairs
  show `z / half-life / hedge / cointegrated (p<0.05)`; PEAD shows
  `EPS surprise / rev surprise / sentiment / catalyst`; plus a macro header.
- Each position gets **one `→` sentence from the LLM**, grounded ONLY in those
  figures — the LLM explains, it never produces or alters numbers (rule 2).

Implementation: `agents.why_explainer.build_why_report(...)` (pure, deterministic
given an injected `explain_fn`) + `llm_explain` (one batched `deepseek-chat`
call). Wired as `CommandHandler("why")` in `connectors/telegram_connector.py`,
authorized to the configured `TELEGRAM_CHAT_ID` only. It replies *"No active
brief for today yet."* when there's no checkpoint/positions, chunks long replies
under Telegram's limit, and on any LLM error falls back to numbers-only — it
never crashes or hangs the bot.

## `/status` command (Telegram)

**`/status`** is an on-demand, **read-only LIVE snapshot pulled straight from the
broker** (`broker.get_account_snapshot()` + `get_positions()`) — not the Redis
checkpoint — so it reflects "right now", independent of the scheduled jobs:

- Header: equity (+cash), **total return** vs `STATUS_STARTING_EQUITY_USD` and
  **daily return** vs the broker's `last_equity` (both shown as % and $), plus the
  open-position count and total unrealized P&L.
- Per position: market value, since-entry and today P&L (% and $), ⬆/⬇ by side.
  Alpaca's unrealized fields are already **signed** for direction (a short that
  falls shows a gain) — rendered as-is.

This is distinct from the scheduled **midday review** (`job_midday`, 12:00 ET),
which reconciles fills and reports dollar P&L from broker positions. `/status` is
manual and emphasizes percentages + portfolio totals; the midday review is
automatic and focuses on fill reconciliation. Built by the pure, network-free
`connectors.status.build_status_report`; no LLM involved.
