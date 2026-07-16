# HANDOFF — GP quality-factor LIVE forward-test (2026-07-09)

Handoff note for a new chat session. Read this, then continue from where we left
off. Discipline first: pre-registration, no fabrication, additive changes,
`make test` + `make lint` green, frozen research params byte-identical.

---

## 0) WHERE WE LEFT OFF (one sentence)

**The GP (gross-profitability) quality-factor forward-test is LIVE on paper** — on a
fresh, clean $100k paper account; on 2026-07-09 pre-open **47/50 orders filled** (3
shorts rejected as non-shortable). The bot is **idle** until the 1 Aug (first trading
day) automatic monthly rebalance. `main` tip: `ca3b37a`. Pending: (a) rotate API
keys, (b) optional Sharadar historical replication.

---

## 1) PROJECT CONTEXT

`hedge_fund` = a paper-first systematic trading platform. Pipeline: pure-quant
strategies -> LLM reasoning -> rule-based risk -> human Telegram approval -> Alpaca
paper broker -> journal + daily report. LangGraph + Redis checkpoint. Runs 24/7 on a
Hetzner VPS: **root@128.140.47.75**, `/root/hedge_fund`, docker compose service
**`app`** (+ `redis`). Rules: `CLAUDE.md`. Deploy = **rsync (not git)** to the VPS +
`docker compose up -d --build app`.

Non-negotiables: additive; no fabricated/LLM numbers; native floats / JSON-safe; DI;
config via `config/settings.py`; one logical change per commit; conventional commits;
ASCII; frozen research params (`qualfactor/lowvol/peadmc/params.py`) stay
BYTE-IDENTICAL.

---

## 2) WHAT WE DID TODAY (chronological)

### A) INCIDENT resolved (morning)
A "-18% loss" panic on the paper account was actually a **glitch** (phantom positions
not explained by any trade), not a real market loss. Root cause: the live 60s loop
churning on bad-data names (ZGN/AVAV/BB — phantom -100% PEAD shorts) plus stop-loss /
close bugs. **Migrated to a fresh, clean $100k paper account** (server `.env` updated
with the new key; the old glitched account abandoned). `scripts/diagnose_account.py` =
read-only Alpaca diagnostic (written during this incident; later accidentally deleted
and restored — commit `ca3b37a`).

### B) LIVE-PATH BUG FIXES (deployed)
1. **Runaway close-loop** -> `risk/close_guard.py` (per-symbol idempotency +
   circuit-breaker) + data-sanity guards (`order_min_price_usd=1.0`,
   `risk_live_max_plausible_loss_pct=0.95`). Commits `506bbd4/bdfa65c/c3db478`.
2. **cancel-order bug**: after `close_position`, the account-wide `cancel_all_orders`
   cancelled its own just-submitted flatten -> **per-symbol `cancel_orders_for`**
   (cancel-before-close). This was the real reason stop-losses never actually closed a
   position. `77802f3/b2ee77f/13d24f2`.
3. **Telegram "Event loop is closed"** -> fresh Bot per outbound send (`async with`),
   plus truthful stop-loss wording ("closed" only when the position actually cleared).
   `fa1f2bd/f7c7a0f`.
4. **.dockerignore data/** (COPY . . was baking the 4.2GB `data/` tree into the image
   and filling the VPS disk). `b09f162`.

### C) ML training-set data-sanity (offline, non-destructive)
`ml/dataset.py:build_matrix` -> a sanity filter dropping bad-data observations;
additive `excluded_reason` column + `scripts/audit_ml_observations.py`. ML is still
dormant (`ML_MIN_TRAIN_OBS=60`), no card exported -> `meta_score` NULL, gates nothing.
`bca2df6/8671ddd/13018f6/764a731`.

### D) v2 EDGE: GP gross-profitability quality factor
- **Phase A** PIT fundamentals data layer (`fundpanel/`, EODHD
  `get_fundamentals_history`, `filing_date` as the PIT anchor;
  `scripts/diagnose_eodhd_fundamentals.py`).
- **Test** (frozen `qualfactor/`, 2015-2026, PIT tier1+2, dollar+sector-neutral
  quintile) -> **NO-GO** (family test #12, N=12): passed all 5 headline bars
  (net Sharpe 0.46, PF 1.08, %pos 81%, maxDD 11.6%, |beta| 0.04) but **DSR 0.028 <<
  0.95**. The program's closest near-miss (clean market-neutral, all-weather; the
  binding constraint is the return DISTRIBUTION + multiple-testing penalty, not a beta
  leak). Recorded in `docs/research/edge-research-log.md` **section 15** +
  `RESEARCH_SUMMARY.md` (verdict table updated to 12). `results/qualfactor_gp_result.json`.

### E) LIVE GP FORWARD-TEST (the big new thing — NOW LIVE)
Decision: **forward-test GP live on paper** (NOT a deploy — it's NO-GO; but a shadow
forward-test is legitimate; the thing that could actually earn the DSR is the Sharadar
historical replication).
- `strategies/gp_live.py`: the live GP book (imports the frozen `qualfactor` def),
  monthly rebalance, dollar+sector-neutral, **top-25/leg cap** (for $100k tradability),
  committed `universe/live_tier1_2.json` (1500 names + embedded GICS sectors).
- `live_strategies=["gp"]` (config) -> PEAD/pairs OFF but not deleted (reversible:
  `live_strategies=["pead","pairs"]`).
- `GP_REBALANCE_NOW` on-demand trigger (fire-once), `GP_DRY_RUN` toggle.
- **Whole-basket Telegram approval** (not per-position — 50 names as one unit;
  cherry-picking would break neutrality). `/resume` = kill switch, `/resume_gp` =
  drawdown-halt (separate, deliberate).
- **GP risk config** (the live risk engine recalibrated to fit a broad factor book;
  frozen params UNTOUCHED):
  - correlation check exempt for GP (`risk_correlation_check_strategies=["pead","pairs"]`)
    -- a factor book legitimately holds correlated same-sector names.
  - pre-trade DD gate exempt for GP (`risk_max_drawdown_check_strategies=["pead","pairs"]`)
    -- the static-hold/shortest-window estimate mis-fits a monthly-rotating book.
  - **rolling HWM drawdown monitor** (`risk_rolling_drawdown_limit=0.20`, alert+halt,
    `risk_rolling_dd_liquidate=False`) -- GP's real live DD control. State:
    `data/rolling_dd_state.json` (on the /app/data volume).
- **Sector caching**: the committed universe file carries sectors -> zero live sector
  fetch per rebalance (without it the basket collapsed to 0). `6680827/8b5f315`.
- **Shortability fix**: the short leg only holds names the broker will let us short
  (LCID/SPCE/WOLF were rejected live with "cannot be sold short"). The full-universe
  ranking is unchanged; only the short pool drops non-shortable names + backfills with
  the next-lowest-GP shortable name in each sector; if a sector runs out of shortable
  names it trims the matching longs too (stays neutral, no net-long tilt).
  `23c74c8/6ba4893/03cd1c0/069516c`.
- **GO-LIVE (2026-07-09, pre-open):** GP_DRY_RUN=false + GP_REBALANCE_NOW=true ->
  whole-basket approval -> **Approve** -> **47/50 orders filled.** 3 shorts (LCID,
  SPCE, WOLF) rejected with "asset cannot be sold short" (code 42210000) -> the book is
  **~$6k net LONG** this month (25 longs $50k / 22 shorts $44k), gross ~$94k. Minor
  (paper), disclosed; the shortability fix cleans this up at the next rebalance (1 Aug).
  Left with **GP_DRY_RUN=false, GP_REBALANCE_NOW=false**.

---

## 3) CURRENT STATE

- **GP forward-test is LIVE** — fresh clean $100k paper account, VPS
  `/root/hedge_fund`, docker `app`. The basket is in; the bot is idle until 1 Aug
  (risk monitor + rolling-DD guard + per-name stop are watching).
- **1 Aug** (first trading day): automatic + live rebalance -> computes the new basket
  -> DIFFs vs current positions (keep survivors, close dropped names, open new ones) ->
  Telegram whole-basket approval -> you approve.
- PEAD/pairs are OFF live (behind the flag, reversible).
- `main` = `ca3b37a`, in sync with origin, all fixes deployed to the VPS.
- Server `.env`: `live_strategies` defaults to `["gp"]`, `GP_DRY_RUN=false`,
  `GP_REBALANCE_NOW=false`, `ALPACA_PAPER=true`.

---

## 4) PENDING (for the next session)

1. **[deployed] Shortability fix** -> takes effect at the 1 Aug rebalance; the short
   leg becomes fully neutral. No further action.
2. **[TODO] Rotate API keys** — the full `.env` (all keys) was pasted into chat today.
   Rotate: Telegram bot token (BotFather `/revoke`), Polygon, EODHD, DeepSeek (paid
   ones first); FRED + Alpaca-paper are low priority. After each rotation, update the
   server `.env` + `docker compose up -d --force-recreate app`.
3. **[TODO, deferred] Sharadar SF1/SFA** (~$70/mo, cancelable) -> a **historical
   replication** of GP (1998-2026, survivorship-free, incl. 2000/2008, As-Reported/ARQ
   PIT). This is the **fast statistical verdict** (setup ~a few days, run ~minutes).
   The forward paper-test is slow (validating a 0.46 Sharpe takes ~15-20 years). The
   independent replication is the legitimate way to overcome the DSR. Note: UNIVPM has
   NO WRDS/Compustat (checked); a student/friend account = ToS violation + academic
   license bars commercial use. Sharadar is the correct (commercial) license.
4. **Watch (mechanics, not P&L):** is the GP book market-neutral (equity independent of
   the S&P, beta ~0), are drawdowns within the modeled range, no errors / stuck
   positions. First day/week P&L is MEANINGLESS (a 0.46 Sharpe -> ~±$1000 daily noise
   vs ~$15/day expected edge).

---

## 5) KEY FACTS / DISCIPLINE

- **House law:** frozen params are never moved, DSR>=0.95, pre-registration. **GP is
  NO-GO** — the forward-test is a SHADOW / observation, NOT a validated, deployable
  edge. Never describe GP as "a working strategy."
- **What GP is:** a monthly, dollar+sector-neutral quality factor. Long high-GP, short
  low-GP. Modest return + market-neutral (not an S&P-beater, a **diversifier**). The
  short leg is FRAGILE: borrow cost (300bps -> Sharpe 0.20) + shortability + squeeze
  risk = its Achilles heel. The live test surfaced this (3 names not shortable).
- **The risk checks were recalibrated FOR GP** because the old risk engine was tuned
  for the small, concentrated PEAD/pairs books and gave false positives on a broad
  factor book. Each exemption was justified (correlation, pre-trade DD), and the right
  tool for DD (a rolling HWM monitor) was added. This is NOT overfitting (an
  operational live limit, not a research bar).

---

## 6) COMMANDS / KEY FILES

Deploy (Mac -> VPS):
```
cd ~/Projects/equity-anomaly-research-platform
git push origin main
rsync -av --exclude '.git' --exclude 'venv' --exclude '.venv' --exclude '__pycache__' \
  --exclude '*.pyc' --exclude '.env' --exclude 'data' --exclude '.pytest_cache' \
  --exclude '.ruff_cache' --exclude '.DS_Store' \
  ~/Projects/equity-anomaly-research-platform/ root@128.140.47.75:/root/hedge_fund/
ssh root@128.140.47.75 'cd /root/hedge_fund && docker compose up -d --build app'
```
Trigger GP manually (test): server `.env` -> `GP_REBALANCE_NOW=true` (+ optionally
`GP_DRY_RUN=true`) -> `docker compose up -d --force-recreate app` -> ~15s -> Telegram
basket -> approve. Then set `GP_REBALANCE_NOW=false` + recreate.

Local tools (venv active, repo root):
```
PYTHONPATH=. python scripts/preview_gp_basket.py       # show the GP basket (no orders)
PYTHONPATH=. python scripts/diagnose_account.py        # account diagnostic (read-only)
```

Key files:
- `strategies/gp_live.py` (live GP book), `qualfactor/` (FROZEN factor def),
  `fundpanel/` (PIT fundamentals), `universe/live_tier1_2.json` (live universe +
  sectors), `scripts/refresh_live_universe.py` (quarterly universe refresh).
- `risk/live_monitor.py` (rolling DD + stop), `risk/close_guard.py`,
  `risk/rule_engine.py`.
- `config/settings.py` (all GP/risk flags), `graph/nodes.py` (pipeline routing),
  `scheduler.py` (monthly cadence + on-demand trigger).
- Canonical research: `docs/research/edge-research-log.md` (§15 = GP),
  `RESEARCH_SUMMARY.md`, `docs/research/dsr-rule.md`.

---

## 7) SERVER ACCESS & OPS

**Host:** Hetzner VPS, Ubuntu, `root@128.140.47.75` (4GB, ~37GB disk). Also saved in
Remote Desktop Manager as the "Hetzner Sunucu" SSH connection.
**Auth:** SSH key `~/.ssh/id_ed25519` (passphrase-protected; stored in the SSH agent
/ RDM). The key and passphrase are NEVER committed or written into any doc.
**Project dir:** `/root/hedge_fund` (NOT a git repo — code arrives by `rsync` from the
Mac; see §6). The `.env` lives here (secrets, not in git).

Connect:
```
ssh -o ServerAliveInterval=30 root@128.140.47.75          # or RDM "Hetzner Sunucu"
```

Containers (`docker compose`, run from `/root/hedge_fund`):
- `app`  = `python scheduler.py` — the live bot (pipeline + live risk loop + Telegram).
- `redis` = redis-stack (LangGraph checkpointer). `restart: unless-stopped`.
- Named volume `appdata` -> `/app/data` (persists `trades.db`, the GP fundamentals /
  sector caches, `rolling_dd_state.json`). Survives rebuilds.

Common ops (from `/root/hedge_fund`):
```
docker compose ps                          # container status
docker compose logs -f app                 # follow logs (Ctrl+C = detach, not stop)
docker compose logs app --tail 30          # recent logs
docker compose up -d --force-recreate app  # restart + re-read .env (no rebuild)
docker compose up -d --build app           # rebuild after a code change (post-rsync)
docker compose stop app                    # stop the bot (stays down until `up`)
docker system prune -af                    # reclaim disk (keeps named volumes)
nano .env                                  # edit env, then --force-recreate
```

Telegram operator controls: `/health` (broker/redis/market_data/live_loop/pipeline/
control_switch), `/resume` (clears the global kill switch), `/resume_gp` (clears only
the GP rolling-drawdown halt).

Server `.env` (NOT in git) holds: `ALPACA_*` (paper), `POLYGON/EODHD/FRED/DEEPSEEK`
keys, `TELEGRAM_BOT_TOKEN`, and the GP flags (`live_strategies`, `GP_DRY_RUN`,
`GP_REBALANCE_NOW`). Rotate the API keys periodically; never paste them into chat/docs.
