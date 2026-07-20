"""
config/settings.py — unified, typed application settings.

ONE pydantic-settings model is the single source of truth for every tunable
knob, grouped into sections (data, risk, analytics, broker, ai). Values come
from the process environment (populated by python-dotenv in the entrypoints),
with defaults that EXACTLY match the previously hard-coded values — so migrating
data_config / risk.config to read through this changes no behavior. Unlike the
old silent os.getenv fallbacks, an invalid value now fails fast at startup via
pydantic validation.

Field names are the lowercase of their env var (pydantic matches them
case-insensitively), e.g. risk_gross_exposure_limit ← RISK_GROSS_EXPOSURE_LIMIT.
Unknown env vars (API keys, etc.) are ignored.
"""

from __future__ import annotations

import threading

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    # ── data (market-data layer) ──────────────────────────────────────────────
    marketdata_ttl_closes_sec: float = 300.0
    marketdata_ttl_news_sec: float = 300.0
    marketdata_ttl_earnings_sec: float = 3600.0
    marketdata_ttl_fred_sec: float = 3600.0
    marketdata_ttl_fundamentals_sec: float = 86400.0
    marketdata_rate_window_sec: float = 60.0
    marketdata_rate_polygon_per_window: int = 5
    marketdata_rate_eodhd_per_window: int = 20
    marketdata_rate_fred_per_window: int = 120

    # ── risk ──────────────────────────────────────────────────────────────────
    risk_gross_exposure_limit: float = 1.50
    # Net exposure posture: 1.00 let the book run fully directional, contradicting
    # the market-neutral framing. 0.50 = partial neutrality — pairs net ~0 and
    # PEAD adds a bounded directional tilt (≤50% of capital). Posture choice.
    risk_net_exposure_limit: float = 0.50
    risk_single_position_limit: float = 0.10
    # Diversification: 3 forced a toy, concentrated book. 10 lets pairs/PEAD hold
    # a diversified set of smaller positions; single-position + gross/net caps
    # still bind. A two-leg pair counts as ONE position toward this cap.
    risk_max_positions_per_strategy: int = 10
    # A diversified cross-sectional book (the GP quality shadow-test) is inherently
    # many-name, so it gets its own per-strategy position cap; pead/pairs keep the
    # cap above. Applies only to signals tagged strategy="gp".
    risk_max_positions_gp: int = 60
    risk_var_limit_pct: float = 0.02
    risk_volatility_lookback: int = 20
    risk_returns_lookback: int = 252
    risk_returns_min_obs: int = 30
    risk_max_drawdown_limit: float = 0.25
    # The PRE-TRADE estimated-max-drawdown gate is a static-hold historical simulation
    # over the shortest-history name's window. That fits the small pead/pairs books held
    # roughly static over days/weeks, but MIS-FITS a ~50-name monthly-rotating,
    # market-neutral quintile factor book (strategy="gp"): it assumes today's extreme-GP
    # names are held statically for the whole lookback (no monthly rebalancing) and
    # truncates the window to the newest IPO in the book, so it OVERESTIMATES. So the
    # gate governs ONLY the strategies listed here; a gp book's DD is still COMPUTED and
    # reported, but not rejected here -- its live control is the rolling high-water-mark
    # drawdown monitor (risk/live_monitor.py). Add "gp" to re-enable the pre-trade gate.
    risk_max_drawdown_check_strategies: list[str] = ["pead", "pairs"]
    risk_sector_net_exposure_limit: float = 0.40
    risk_pair_total_exposure_limit: float = 0.80
    risk_max_pair_gross: float = 0.25
    risk_correlation_limit: float = 0.80
    risk_correlation_lookback: int = 60
    risk_correlation_enabled: bool = False
    # The pairwise-correlation gate suits the small, concentrated pead/pairs books.
    # A diversified sector-neutral quintile FACTOR book (strategy="gp") legitimately
    # holds correlated same-sector names (crypto miners in the short leg, semis in the
    # long leg); its risk is controlled by breadth + dollar/sector-neutrality, not by
    # pairwise decorrelation. So the correlation check governs ONLY the strategies
    # listed here; a signal in any other strategy (gp) is exempt. Add "gp" to re-enable
    # it for the GP book. All OTHER risk checks still apply to gp.
    risk_correlation_check_strategies: list[str] = ["pead", "pairs"]
    risk_intraday_loss_limit: float = 0.03
    risk_single_position_stop: float = 0.08
    # The per-name -8% stop suits the small, idiosyncratic pead/pairs books, where one
    # name is a large slice and a sharp adverse move is real single-name risk. It MIS-FITS
    # a ~50-name dollar/sector-neutral monthly-rotating quintile factor book
    # (strategy="gp"): each name is only ~2% of a diversified book (a single -8% dip is
    # within normal cross-sectional noise), and the FROZEN qualfactor backtest (Sharpe
    # 0.46) had NO per-name stops -- it holds the quintile book through the month and
    # rebalances monthly. Stopping a mean-reverting factor name at a local dip (and not
    # re-establishing until the next rebalance) makes the LIVE book a DIFFERENT strategy
    # than the registered one and is a drag, not protection. So the per-name stop governs
    # ONLY the strategies listed here; a gp name is exempt -- its live risk is the rolling
    # high-water-mark drawdown monitor (20% HWM) + kill switch + bad-data guard + monthly
    # rebalance. A held name is resolved to its strategy via the trade journal's
    # strategy_tag; an UNRESOLVED name keeps the stop (fail-safe). Add "gp" to re-enable
    # the per-name stop for the GP book.
    risk_single_position_stop_strategies: list[str] = ["pead", "pairs"]
    risk_liquidate_on_breach: bool = False
    # Live-monitor data-sanity + anti-runaway guards (see risk/close_guard.py).
    # A per-position unrealised loss worse than this is treated as corrupt/stale
    # data, NOT a real loss (a cash long cannot lose > 100%; a feed showing
    # ~-100% is a phantom/bad price, e.g. a halted/delisted name). Such a
    # position is left OPEN and alerted for manual review rather than auto-closed.
    risk_live_max_plausible_loss_pct: float = 0.95  # 95%
    # Circuit-breaker: after this many consecutive close attempts on a name that
    # never clears (e.g. a broker-rejected short-sale flatten canceled 0-fill),
    # stop resubmitting the close and alert the operator once. Prevents the 60s
    # live loop from re-sending an un-fillable close every cycle.
    risk_live_close_max_attempts: int = 3
    # Rolling high-water-mark drawdown monitor (risk/live_monitor.py). Account-level:
    # each 60s cycle tracks peak equity (HWM) and the peak-to-trough decline. On a
    # decline >= the limit it BREACHES -> alert + cancel open orders + HALT further GP
    # rebalances until an operator /resume (auto-liquidate only if the liquidate flag is
    # set; default OFF, mirroring the intraday breach). HWM + halted flag persist across
    # restarts in the state file (on the /app/data volume) so a restart never resets the
    # HWM. This is the correct DD control for the monthly-rotating GP factor book (vs the
    # pre-trade static-hold estimate, which is exempted for gp above).
    risk_rolling_drawdown_limit: float = 0.20
    risk_rolling_dd_liquidate: bool = False
    risk_rolling_dd_state_path: str = "data/rolling_dd_state.json"

    # ── control (global kill switch — control/switch.py) ────────────────────────
    # Redis connection for the transport-agnostic control plane (kill switch).
    # Maps from the REDIS_URL env var (case-insensitive); same default the graph
    # checkpointer uses, so both point at one Redis.
    redis_url: str = "redis://localhost:6379"
    # Redis key holding the active/inactive flag ({"active", "reason", "changed_at"}).
    control_redis_key: str = "hedge_fund:control:active"
    # Operator surface transport (registry-selected, like broker/data providers).
    control_channel: str = "telegram"
    # Prefix for control-store heartbeat keys (liveness of loops/pipeline).
    control_heartbeat_prefix: str = "hedge_fund:control:heartbeat:"
    # Health: a heartbeat older than this is "stale". The live loop ticks every ~60s
    # (3 missed ticks -> stale). Pipeline staleness is CADENCE-AWARE (chosen in
    # control/health._pipeline_max_age_sec by the active live_strategies): a DAILY book
    # (pead/pairs) uses the tight 26h threshold (a missed daily run); a MONTHLY book (gp
    # rebalances on the first trading day of the month) uses the ~35-day threshold, so a
    # legitimately idle pipeline between monthly rebalances is not flagged stale.
    health_live_loop_max_age_sec: float = 180.0
    health_pipeline_max_age_sec: float = 93600.0  # 26h -- daily pead/pairs cadence
    health_pipeline_max_age_sec_monthly: float = 3024000.0  # 35 days -- gp monthly cadence

    # ── status command ──────────────────────────────────────────────────────────
    # Baseline equity for the /status total-return figure. Set to the paper
    # account's starting value; for a live account set it to your funding amount.
    status_starting_equity_usd: float = 100000.0

    # ── analytics ─────────────────────────────────────────────────────────────
    analytics_db_path: str = "./analytics/trades.db"
    analytics_rf_annual: float = 0.0
    analytics_min_obs: int = 20
    analytics_benchmark: str = "SPY"

    # ── pairs strategy ──────────────────────────────────────────────────────────
    # Formation window for the cointegration test + hedge-ratio estimation. 60
    # trading days is too short to establish cointegration (spurious); the
    # literature uses a ~12-month formation period (Gatev, Goetzmann & Rouwenhorst
    # 2006). The z-score is computed on a shorter recent window of the spread.
    pairs_formation_days: int = 252  # ~1y cointegration/hedge-ratio window
    pairs_zscore_days: int = 60  # trailing window for the spread z-score
    pairs_min_observations: int = 200  # min usable history; else surface loudly
    pairs_z_entry: float = 2.0  # textbook entry threshold (|z| > 2σ)
    # Mean-reversion EXIT: close both legs once the spread has reverted to within
    # z_exit of its mean (profit realization). Matches the z_exit=0.5 already
    # referenced by run_pairs_strategy.
    pairs_z_exit: float = 0.5
    # Spread STOP-LOSS (risk overlay). A spread that keeps DIVERGING instead of
    # reverting is the main failure mode (a broken-cointegration pair held to
    # max_hold for a large loss). z_stop caps it on both sides:
    #   ENTRY only when z_entry <= |z| < z_stop (a blown-out spread is not a clean
    #          mean-reversion entry — skip it);
    #   EXIT   an open position once |z| >= z_stop (diverging further — cut it).
    # The same value drives the live exits and the backtest (single source). 3.5σ
    # sits well beyond the 2.0σ entry so normal entries are unaffected.
    pairs_z_stop: float = 3.5

    # ── PEAD strategy ─────────────────────────────────────────────────────────
    # Post-earnings drift decays within ~1–3 months; cap the holding period so
    # PEAD names don't linger indefinitely (they otherwise never close today).
    pead_max_hold_days: int = 10  # trading days (weekday-based) before forced exit
    # Data-quality plausibility bound: an |EPS surprise| above this is treated as
    # a data artifact (e.g. EODHD's actual=0 placeholder → ±100%) and skipped.
    pead_max_abs_surprise: float = 1.0  # 100% — beyond this is almost certainly bad data

    # ── order building (connectors/order_builder.py) ───────────────────────────
    # Data-sanity floor: refuse to size an order off a last price below this.
    # A stale/corrupt sub-dollar print (halted/delisted name showing an apparent
    # ~-100% collapse) otherwise passes the price>0 check and becomes a phantom
    # short. Names this thin are outside the tradable universe anyway.
    order_min_price_usd: float = 1.0

    # ── live strategy selection + GP quality shadow-test (strategies/gp_live.py) ──
    # Which strategy set the LIVE pipeline trades. The GP quality book is a forward
    # (paper) out-of-sample shadow-test of the frozen qualfactor factor -- it does
    # NOT bypass the risk engine or the human Telegram gate, and it is NOT a claim
    # that GP is validated. Set to ["pead", "pairs"] to restore the previous book
    # (both strategy sets are preserved, only gated off).
    live_strategies: list[str] = ["gp"]
    # DRY-RUN: the first rebalance(s) compute the intended basket and Telegram it for
    # review, placing NO orders. Flip to False to place real paper orders (still
    # through the human gate). Default ON for safety.
    gp_dry_run: bool = True
    # ON-DEMAND kickoff: when True, the scheduler runs ONE GP rebalance shortly after
    # startup via the SAME code path as the scheduled first-trading-day rebalance (build
    # basket -> risk gate -> human Telegram gate -> execute, respecting gp_dry_run), so
    # the forward-test can start now instead of waiting for the monthly cadence. It fires
    # exactly ONCE per process start; it is NOT auto-unset -- unset GP_REBALANCE_NOW after
    # the first run to avoid re-triggering on the next restart. The monthly cadence and
    # the daily pead/pairs path are unaffected.
    gp_rebalance_now: bool = False
    # Human-gate approval UI. The per-position toggle keyboard suits the small
    # PEAD/pairs books, but a ~50-name factor basket overflows Telegram's inline
    # keyboard AND must be approved as ONE UNIT -- cherry-picking names would break the
    # dollar/sector-neutrality a systematic factor rebalance is built on. So a book is
    # approved WHOLE (single Approve-all / Reject-all keyboard) when it contains any of
    # these strategies OR has at least this many positions; smaller pead/pairs books
    # keep the per-position toggles unchanged.
    approval_whole_basket_strategies: list[str] = ["gp"]
    approval_whole_basket_min_positions: int = 20
    # ── Execution mode (step B of the execution-cost-reduction effort) ──────────
    # WHEN + WHAT order type the live book submits. Default "market_on_open" is TODAY'S
    # behaviour (pre-market DAY market orders that fill at the 09:30 open) and is byte-
    # equivalent -- nothing changes unless this is deliberately set. Options:
    #   market_on_open  -> submit on approval, DAY market (default; the ~52 bps / open cost).
    #   midday_market   -> DAY market, submitted DURING the ET window below by a scheduled job.
    #   market_on_close -> Alpaca MOC (time_in_force cls), submitted before the 15:50 ET cutoff.
    # Only submission timing + order type change; signal/risk/approval/journal/kill-switch stay.
    execution_mode: str = "market_on_open"
    # Midday window (ET wall-clock; DST handled). The deferred job fires at the start.
    execution_midday_start_et: str = "13:00"
    execution_midday_end_et: str = "15:00"
    # market_on_close: the deferred job fires at execution_moc_submit_et (20-min margin) and
    # submission is refused past execution_moc_cutoff_et (Alpaca rejects cls after 15:50 ET).
    execution_moc_submit_et: str = "15:30"
    execution_moc_cutoff_et: str = "15:50"
    # $100k whole-share tradability: rank GP over the frozen tier1+2 universe but
    # trade only the top-K names by |GP| per leg, so per-name notional is meaningful
    # (a disclosed capacity cap; the GP formula / quintile / sector- & dollar-neutral
    # construction are the FROZEN qualfactor definition, imported not re-typed).
    gp_max_names_per_leg: int = 25
    # Live GP uses CURRENT EODHD fundamentals (survivorship/PIT is a backtest-only
    # concern). Cache the monthly universe fetch on disk and refresh when older than
    # the TTL, to respect EODHD rate limits across the month.
    gp_fundamentals_cache_path: str = "data/live_gp_fundamentals.json"
    gp_fundamentals_max_age_days: int = 30
    # Per-ticker GICS sector for the sector-neutral quintile construction. Sectors are
    # resolved committed-seed (universe file) -> persistent disk cache -> live fetch for
    # any name still missing, then cached. Without this cache the ~1500 live sector
    # lookups get rate-limited to empty every run, collapsing the sector-neutral book to
    # zero names. Long TTL: sectors rarely change. On the /app/data volume like the
    # fundamentals cache, so it survives restarts.
    gp_sectors_cache_path: str = "data/live_gp_sectors.json"
    gp_sectors_max_age_days: int = 90
    # Broker shortability for the GP SHORT leg. The bottom-GP-quintile names the short
    # leg targets are exactly the hard-to-borrow / non-shortable speculative tickers
    # Alpaca rejects (code 42210000) -- placing 25 longs but <25 shorts leaves the book
    # net-long. Query Alpaca's per-asset shortable / easy_to_borrow flags for the short
    # candidates and cache them on the /app/data volume (short TTL: flags change slowly
    # but a name that BECOMES non-shortable must be caught within the monthly cadence,
    # so a stale cache is fully refetched). Only the short leg is affected; the GP
    # ranking and the long leg are untouched.
    gp_shortable_cache_path: str = "data/live_gp_shortable.json"
    gp_shortable_max_age_days: int = 7
    # Shortability policy: when False (default), a name counts as short-eligible if
    # Alpaca reports shortable=True -- that alone means the broker will accept the short,
    # which is exactly what fixes the observed rejects. When True, require
    # easy_to_borrow=True as well (the stricter no-locate / low-borrow-fee subset); this
    # is more conservative about borrow cost but shrinks the short universe and can tilt
    # it, so it is off by default. Raw flags are cached so flipping this needs no refetch.
    gp_require_easy_to_borrow: bool = False
    # COMMITTED current-universe list the LIVE GP book reads at runtime. It lives
    # OUTSIDE data/ on purpose: data/ is excluded from the image (.dockerignore) and
    # shadowed by the /app/data volume, so the live container cannot read the
    # pituniverse snapshots. Regenerate quarterly with scripts/refresh_live_universe.py.
    live_universe_path: str = "universe/live_tier1_2.json"

    # OFFLINE proof-of-edge (peadbt/) only: minimum |EPS surprise| to take a signed
    # trade. 0.0 = trade every plausible signed surprise (the base-edge default);
    # raise it to test whether a bigger-surprise subset drifts harder. Not read by
    # the live strategy (which uses its own SURPRISE_THRESHOLD on a blended signal).
    pead_surprise_threshold: float = 0.0
    # OFFLINE proof-of-edge (peadbt/) risk control: cap TOTAL marked GROSS exposure
    # of the overlapping book to this multiple of capital (e.g. 1.5 = 150%). When a
    # new entry would breach the cap it is SIZED DOWN to the remaining headroom (and
    # skipped if none remains) — no look-ahead, uses only the current book. None =
    # UNCAPPED (the base-edge default; a large universe then floats to huge leverage,
    # which is exactly what this bounds). Scale-like: caps drawdown magnitude while
    # leaving the risk-adjusted edge (Sharpe/PF/hit-rate) essentially intact.
    pead_max_gross_exposure: float | None = None

    # ── macro regime ──────────────────────────────────────────────────────────
    # Growth signal for the regime overlay. ISM/NAPM PMI series were removed from
    # FRED (verified: 400 "series does not exist"), and MANEMP is an employment
    # LEVEL (~12.6M) — not a 0–100 PMI. CFNAIMA3 (Chicago Fed National Activity
    # Index, 3-month MA) is a mean-zero growth index where >0 means above-trend
    # growth, so the economically-correct expansion test is value > 0.
    macro_growth_series: str = "CFNAIMA3"
    macro_growth_cutoff: float = 0.0

    # ── ML (Phase 1: offline meta-labeling) ──────────────────────────────────────
    # All OFFLINE-only; the live scheduler never imports the ml/ trainer. A
    # meta-labeling model is a SECONDARY classifier that scores each primary
    # strategy signal P(win) so a later (Phase 2) shadow gate can size/skip — it
    # never replaces the deterministic strategy or risk math.
    # Refuse to "train" on too little data — below this many closed observations
    # the trainer reports insufficient_data instead of fitting noise.
    ml_min_train_obs: int = 60
    ml_walk_forward_splits: int = 5  # expanding-window walk-forward folds
    # Embargo as a fraction of the sample, dropping train rows whose label window
    # abuts the test window — prevents leakage from overlapping holding periods.
    ml_embargo_pct: float = 0.02
    ml_model: str = "gradient_boosting"  # gradient_boosting | logistic
    # A trained model is only "useful" if its out-of-sample precision clears this;
    # below it the trainer flags the model low_precision (don't gate on it yet).
    ml_min_precision: float = 0.55
    # ── Phase 2: shadow scoring ──
    # SHADOW only: at decision time we log each signal's P(win) from a deployed
    # model card — sizing/decisions are NOT changed. Inert until a card exists.
    ml_shadow_enabled: bool = True
    # Directory holding per-strategy logistic model cards ({strategy}.json). Empty
    # → derived from the analytics DB directory, so cards land on the same
    # persistent volume as the journal (survives container rebuilds) with no
    # compose change. The OFFLINE trainer writes cards here; the live numpy scorer
    # reads them (no scikit-learn at runtime).
    ml_model_card_dir: str = ""
    # ── training-set data sanity (OFFLINE only — ml/dataset.py:_is_trainable) ──
    # A read-time boundary that keeps phantom/bad-data trades (the halted/delisted
    # or stale sub-$1 names behind the live incident) OUT of the trainable matrix.
    # Non-destructive: rows are excluded from X/y, never deleted or relabeled.
    # These thresholds are committed BEFORE any model card is exported and are not
    # tuned to results. See docs/ml/ml-capture.md.
    #
    # Outer absolute-return sanity cap: |realized_return_pct| beyond this is
    # corrupt data, not a real outcome. An equity round-trip over our holding
    # windows (PEAD <= pead_max_hold_days, pairs mean-reversion) cannot legitimately
    # return +/-1000%; this is a loose garbage-catcher, NOT a performance knob. The
    # side-aware mathematical bounds (long >= -100%, short <= +100%) live as
    # documented constants in ml/dataset.py. The sub-$1 entry-price signature reuses
    # the live order_min_price_usd (single source of truth) rather than a new value.
    ml_max_plausible_return_pct: float = 10.0  # 1000%
    # Explicit, human-reviewed quarantine (comma-separated; empty by default so we
    # never blanket-exclude a real ticker). Add specific obs_ids after reviewing the
    # scripts/audit_ml_observations.py report; tickers only for names known bad.
    ml_quarantine_tickers: str = ""
    ml_quarantine_obs_ids: str = ""

    # ── broker ────────────────────────────────────────────────────────────────
    broker: str = "alpaca"
    alpaca_paper: bool = True
    # Equity-curve window pulled from Alpaca's portfolio-history endpoint (feeds the
    # daily performance report and scripts/equity_chart.py). Defaults match Alpaca's
    # own defaults; "1D" timeframe keeps it daily (one equity point per session).
    alpaca_portfolio_period: str = "1M"  # e.g. 1D, 1W, 1M, 3M, 1A, all
    alpaca_portfolio_timeframe: str = "1D"  # 1Min, 5Min, 15Min, 1H, 1D

    # ── backtest engine (OFFLINE / dev-only — never imported by the scheduler) ──
    # Deterministic point-in-time pairs backtester. All sizing/cost knobs live
    # here so a run is reproducible from config. The headline result is ALWAYS net
    # of costs; gross is reported side-by-side.
    backtest_initial_capital: float = 100000.0
    # Gross notional opened per pair = pct * initial_capital, split across the two
    # legs by the hedge ratio (q_b = beta * q_a) so the position is beta-neutral.
    backtest_position_notional_pct: float = 0.10
    backtest_commission_per_share: float = 0.0  # Alpaca equities are commission-free
    backtest_commission_bps: float = 0.0  # of notional, per fill
    backtest_slippage_bps: float = 5.0  # half-spread/slippage of notional, per fill
    backtest_min_commission: float = 0.0  # floor per fill
    # Safety cap so a non-reverting spread can't be held forever (trading days).
    backtest_max_hold_days: int = 60
    # Price source for the OFFLINE backtest point-in-time fetches
    # (get_closes_asof / get_bars_asof): "polygon" (default) or "eodhd" (needs
    # the EOD entitlement -- see results/eodhd_capability_probe.json). The live
    # get_closes()/news path stays Polygon regardless of this flag.
    backtest_price_source: str = "polygon"
    # Adjustment convention for the EODHD backtest price source:
    # "split_only" (default) back-adjusts raw closes by SPLITS only, matching
    # Polygon's adjusted=true so windows are the only variable in a
    # replication; "total_return" uses EODHD adjusted_close (splits AND
    # dividends). Ignored when backtest_price_source != "eodhd" (Polygon is
    # always split-only). Caches are namespaced by mode so the two never mix.
    backtest_price_adjustment: str = "split_only"

    # ── statistical-arbitrage backtest (OFFLINE / dev-only — PCA residual reversal)
    # PHASE 0 proof-of-edge for an Avellaneda-Lee (2010) style residual-reversal
    # book. Like backtest_*, these knobs live here so a run is reproducible from
    # config; the scheduler never imports the statarb/ package. Costs reuse the
    # backtest_* CostModel fields (commission/slippage bps); sizing is Phase-0
    # simple (equal-weight, dollar-neutral) — no optimizer yet.
    statarb_initial_capital: float = 100000.0
    # Trailing window (trading days) of the cross-section used at each rebalance to
    # fit the PCA factors + per-stock residuals. ~1y is the Avellaneda-Lee default.
    statarb_lookback_days: int = 252
    # Number of principal components kept as risk factors; the rest is idiosyncratic
    # residual we trade. 15 ≈ the AL "market + sectors" factor count.
    statarb_n_factors: int = 15
    # s-score entry/exit thresholds (standardized OU residual). Open a MEAN-REVERSION
    # bet when |s| exceeds s_open (short if s>+s_open, long if s<-s_open); close once
    # the residual has reverted to |s| < s_close. AL use ~1.25 open / ~0.5 close.
    statarb_s_open: float = 1.25
    statarb_s_close: float = 0.50
    # Gross leverage cap: sum of |target weights| = gross_leverage (× capital). The
    # book is scaled DOLLAR-NEUTRAL within this cap (sum longs = sum shorts).
    statarb_gross_leverage: float = 1.0

    # ── PIT fundamentals panel (OFFLINE, dev-only — fundpanel/; never imported by
    #    the scheduler or the live pipeline) ───────────────────────────────────
    # Labelled-proxy reporting lag. EODHD's quarterly statements usually carry a
    # `filing_date` (the date a quarter was first knowable); when one is ABSENT we
    # do NOT fabricate it — instead the row is treated as knowable at
    # period_end + this many CALENDAR days and FLAGGED as a proxy, so a downstream
    # as-of query never uses a quarter before it could plausibly have been filed.
    # 90 days ~ one fiscal quarter (conservative vs the 40-45d 10-Q deadline), so
    # the proxy leans against look-ahead. See docs/research/pit-universe.md style.
    fundamentals_reporting_lag_days: int = 90

    # ── ai feature flags (providers stay inert without a real backend) ────────
    feature_sentiment_enabled: bool = False
    feature_options_enabled: bool = False
    feature_insider_enabled: bool = False

    # ── sentiment scorer (news → [-1, +1]) ────────────────────────────────────
    # Pluggable backend: "llm" (LLM-API classifier via agents/llm_client, the
    # implemented one) or "finbert" (the legacy FINBERT_URL path, future adapter).
    sentiment_backend: str = "llm"
    sentiment_max_headlines: int = 10  # cap headlines sent to the scorer per ticker
    sentiment_lookback_days: int = 3  # recency window (informational; Polygon news is recent-first)
    sentiment_min_headlines: int = 1  # below this → score is None (insufficient evidence)

    # ── grouped, read-only section views (for callers/printing) ───────────────
    @property
    def data(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("marketdata_")}

    @property
    def risk(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("risk_")}

    @property
    def analytics(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("analytics_")}

    @property
    def macro(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("macro_")}

    @property
    def pairs(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("pairs_")}

    @property
    def pead(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("pead_")}

    @property
    def ml(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("ml_")}

    @property
    def broker_cfg(self) -> dict:
        return {"broker": self.broker, "alpaca_paper": self.alpaca_paper}

    @property
    def ai(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("feature_")}

    @property
    def sentiment(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("sentiment_")}

    @property
    def backtest(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("backtest_")}

    @property
    def statarb(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k.startswith("statarb_")}


# ── documented singleton ────────────────────────────────────────────────────────
_settings: Settings | None = None
_lock = threading.Lock()


def get_settings() -> Settings:
    """Return the process-wide Settings, building (and validating) on first use.
    Raises pydantic ValidationError on a malformed value — fail fast."""
    global _settings
    if _settings is None:
        with _lock:
            if _settings is None:
                _settings = Settings()
    return _settings


def reload_settings() -> Settings:
    """Rebuild settings from the current environment (test/ops helper)."""
    global _settings
    with _lock:
        _settings = Settings()
    return _settings
