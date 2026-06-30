# Session Handoff — 2026-06-30

Quick-start context for a new chat. Read this + `CLAUDE.md` + `ARCHITECTURE.md`.
To resume in a new chat, say: *"Read SESSION_HANDOFF.md and docs/ml_phase0_brief.md,
we're continuing the hedge_fund project."*

## System & deployment

- Paper-first systematic trading platform (LangGraph pipeline + Redis checkpoints,
  rule-based risk, Telegram human gate, Alpaca paper broker). See `CLAUDE.md`.
- **Deployed 24/7 on a Hetzner VPS, IP `128.140.47.75`**, via Docker Compose
  (`redis-stack` + `app` running `scheduler.py`). Paper trading only.
- **Deploy procedure** (from the Mac, repo at `~/Desktop/hedge_fund`):
  ```
  rsync -avz --delete \
    --exclude='.git' --exclude='.claude' --exclude='venv' --exclude='.venv' \
    --exclude='.env' --exclude='__pycache__' --exclude='*.db' --exclude='data' \
    ~/Desktop/hedge_fund/ root@128.140.47.75:/root/hedge_fund/
  ssh root@128.140.47.75 'cd /root/hedge_fund && docker compose up -d --build && docker compose logs app --tail 20'
  ```
  Server `.env` holds the real secrets and is excluded from rsync (never overwritten).
- **Schedule** (cron is US/Eastern; shown in Italy/CEST time):
  pipeline 12:00 · brief 14:30 · market open 15:30 · midday 18:00 · closing 21:30.

## Done this session (all deployed unless noted)

- **Async checkpointer**: `AsyncRedisSaver` + `aget/aupdate_state` + `asetup_checkpointer()`.
- **Timezone bug FIX**: APScheduler was firing in UTC because the string `"US/Eastern"` was
  silently ignored (jobs ran 6h early; empty midday review pre-open). Fix: build a real
  `EASTERN` tzinfo (pytz→ZoneInfo fallback) and pass it to the scheduler **and every
  CronTrigger**. Verified: brief now fires 14:30 Italy, midday 18:00.
- **Automatic exits + anti-stacking**: `risk/position_manager.manage_exits` (pairs
  mean-reversion `PAIRS_Z_EXIT`, PEAD `PEAD_MAX_HOLD_DAYS`), run each 60s live cycle;
  `order_builder.drop_held_orders` wired into `execute_node` (skips names/pairs already held).
- **/why command**: `agents/why_explainer.py` — per-position rationale = real figures
  (code) + 1-sentence LLM explanation. English.
- **PEAD data-quality hardening**: skip placeholder `actual==0` (was producing phantom
  −100% shorts), plausibility bound `PEAD_MAX_ABS_SURPRISE` (1.0), strictly-past report-date
  gate, honest `None` (not 0) for unavailable revenue/sentiment; `/why` + portfolio_agent
  render `n/a`. Audit: `scripts/audit_pead_earnings.py`.
- **/status command**: `connectors/status.py` + `Broker.get_account_snapshot()` — on-demand
  live portfolio snapshot (equity, total & daily return %+$, per-position since-entry & today
  %+$). Config `STATUS_STARTING_EQUITY_USD` (default 100000).
- **Ops**: today the phantom PEAD shorts **ZGN** and **AVAV** were cancelled directly at
  Alpaca before the open. Clean book that filled at open: NVDA/AMD pair + BB long.

## Next up

- **AI news / sentiment layer (planned for next session)** — activate the dormant
  `sentiment` feature slot. The scaffolding already exists: `ai/providers/sentiment.py`
  (`SentimentFeatureProvider`, slot=`sentiment`, currently `available()=False`), the
  registry (`ai/providers/__init__.py`) that auto-aggregates it into the FeatureSet, news
  fetch (`MarketDataService.get_news` → Polygon, cached), `PEADSignal.sentiment_score` +
  PEAD's `_get_sentiment` hook, ML capture already records `sentiment_score` (null today),
  and config flags (`FEATURE_SENTIMENT_ENABLED`, `FINBERT_URL`).
  - **DECISIONS (locked):** Backend = **LLM-API sentiment classifier**, NOT a self-hosted
    FinBERT server. Rationale: the VPS is 2 vCPU / **3.7 GB RAM / 0 swap** (already the 4 GB
    tier); FinBERT resident ~1.5 GB on a no-swap box risks OOM-killing the trader. LLM-API
    adds ~0 RAM (app already calls DeepSeek/Anthropic). Keep it **pluggable**
    (`sentiment_backend = llm | finbert`) so FinBERT can be added later on a bigger box with
    no rework. Scope = **sentiment feature only** (core); briefing-news + event/catalyst
    extraction are later phases.
  - **Plan (additive):** (1) `ai/news_sentiment.py` → `score_news(headlines)`: low-temp
    strict-JSON call via `agents/llm_client`, bounded −1..+1, defensive (no news / parse fail
    → `None`, never fabricate); (2) implement `SentimentFeatureProvider.features_for()` to
    fetch news for ctx tickers + score → `sentiment` block; `available()` gates on
    `FEATURE_SENTIMENT_ENABLED` + backend ready; (3) route PEAD `_get_sentiment` to the same
    scorer (FinBERT path stays behind config as fallback); (4) settings: `sentiment_backend`,
    `sentiment_max_headlines`, `sentiment_lookback`, `sentiment_min_headlines`; (5) ML capture
    `sentiment_score` fills in automatically (optionally add a pairs news feature); (6)
    network-free tests (stub LLM+news), `docs/ai-layer.md` update, deploy. Honor: no-fabrication,
    native floats / JSON-safe, additive (slot exists, no topology change), server-ready.

- **ML Phase 0 — data capture**: DONE & deployed. `ml_observations` table, leak-free
  capture from `execute_node`, `update_outcomes` at every reconcile point. DB persists on
  the `appdata` volume (`/app/data/trades.db`), so capture survives rebuilds. Verified live
  2026-06-30 (journal opened on the volume; 120 tests green).
- **ML Phase 1 — offline meta-labeling harness**: DONE (code committed; verify `make test`
  on the Mac where scikit-learn is installed). New `ml/` package: `dataset.py` (closed obs →
  per-strategy X/y, NaN-preserving), `walk_forward.py` (purge+embargo leak-free CV),
  `meta_label.py` (sklearn trainer, lazy import, insufficient-data/single-class guards, OOS
  metrics). sklearn/joblib are in `requirements-dev.txt` only — the live image stays lean.
  Doc: `docs/ml-phase1.md`. The trainer refuses to fit below `ML_MIN_TRAIN_OBS=60` closed
  obs, so it's harmless to run now; it trains for real as live capture accumulates.
- **ML Phase 2 — shadow-mode scoring**: DONE (code committed; verify `make test` on the Mac).
  Live `execute_node` stores each signal's decision-time `P(win)` in a new
  `ml_observations.meta_score` column (additive migration), gated by `ML_SHADOW_ENABLED`,
  best-effort (never blocks trading), and **inert until a model card exists**. Runtime scoring
  is pure-numpy (`ml/scorer.py`) over a dependency-free logistic **model card** exported
  offline (`ml/meta_label.export_logistic_card`, `scripts/train_meta_models.py`) — so the live
  image still has no scikit-learn. `ml/shadow.py` evaluates stored scores vs realized labels
  (pure-numpy AUC/precision). Cards live under `<analytics DB dir>/meta_models` →
  `/app/data/meta_models` on the appdata volume. Doc: `docs/ml-phase2.md`.
  - **To activate**: (1) offline `python scripts/train_meta_models.py` once ≥`ML_MIN_TRAIN_OBS=60`
    closed obs exist, (2) copy the `{pairs,pead}.json` cards into the server volume
    (`/root/hedge_fund/data/meta_models/`), (3) scorer picks them up — still shadow-only.
- **ML roadmap**: Phase 0 capture ✅ → Phase 1 harness ✅ → Phase 2 shadow scoring ✅ →
  **Phase 3 (next)** monitoring (track live shadow metrics over time) + scheduled offline
  retrain/re-export + — once trust is earned — an additive sizing/skip gate that consumes
  `P(win)` within the existing risk caps. Optional: point-in-time historical backfill
  (connectors gain as-of/end-date methods) to enlarge pairs+macro training data; PEAD
  sentiment/fundamentals stay null for history (no fabrication).

## Open housekeeping (small, not urgent)

- **Rotate the Telegram bot token** — it leaked into logs/chat. `@BotFather` → `/revoke`,
  update server `.env`, restart.
- **Quiet logs + cap size**: set `httpx` log level to WARNING (stops token leaking into
  logs) and add Docker log rotation (`max-size: 10m`, `max-file: 3`) in `docker-compose.yml`.
- `datetime.utcnow()` deprecation warning in `scheduler.py` (cosmetic).
- `live_risk_loop` market-hours window is hardcoded `13:30–20:00 UTC` = correct only in
  summer (EDT); make it DST-aware (use `EASTERN`) before November.
- **Anti-stacking gap**: it checks filled *positions*, not *open orders* — a pre-open
  duplicate approval can still stack. Consider also skipping names with open orders, plus a
  per-symbol `broker.cancel_orders_for(symbol)`.
- Disk on the server: 38G total, ~14% used; ML data is KB/day → never a concern. Build cache
  (~1.5G) reclaimable via `docker builder prune -f`.

## Ground rules (from CLAUDE.md)

Additive only (no topology/strategy-idea rewrites); keep `make test` + `make lint` green;
native floats / JSON-safe state; DI; config via `config/settings.py`; no fabricated data;
never commit `.env`/secrets/`*.db`; paper trading only; all output English.
