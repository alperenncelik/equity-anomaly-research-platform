"""cashprof/params.py -- EXPLORATORY CbOP constants.

NOT a pre-registered params.py. These values are NOT frozen, are NOT registered in
results/test_ledger.json, and carry NO GO/NO-GO/DSR gate. They MIRROR the FROZEN
qualfactor GP conventions (copied here, not imported) so the exploratory CbOP result is
comparable to the GP test -- same universe, window, price adjustment, quintile
construction, rebalance cadence, and market ticker. A later powered CbOP test on
Sharadar would register its own frozen params + ledger entry.
"""

from __future__ import annotations

# ── this harness is EXPLORATORY, not registered ──────────────────────────────
EXPLORATORY = True
REGISTERED = False  # do NOT increment results/test_ledger.json for this run

# ── sample / universe (mirrors qualfactor: survivorship-free tier1+2, 2015+) ──
UNIVERSE_SNAPSHOT_DIR = "data/universes"
UNIVERSE_TIERS = (1, 2)
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"

# ── pricing (mirrors qualfactor) ─────────────────────────────────────────────
PRICE_ADJUSTMENT_PRIMARY = "total_return"
PRICE_ADJUSTMENT_SECONDARY = "split_only"
MARKET_TICKER = "SPY"

# ── PIT fundamentals anchoring ───────────────────────────────────────────────
# Reuse the shared proxy lag (config.settings.fundamentals_reporting_lag_days = 90);
# INCLUDE_PROXY_LAGGED_ROWS mirrors qualfactor -- the real-filing-only variant is a
# reported diagnostic, never a selection gate.
INCLUDE_PROXY_LAGGED_ROWS = True
# YoY-change lag: CbOP differences a balance-sheet stock against ~1 year (4 quarters)
# earlier. Match a prior-year row whose period_end is within this tolerance of t-365d.
YOY_LAG_DAYS = 365
YOY_MATCH_TOLERANCE_DAYS = 45

# ── portfolio construction (mirrors qualfactor: DOLLAR- + SECTOR-neutral, NO beta
#    scaling; beta is a REPORTED diagnostic here, not a target/gate) ───────────
N_BUCKETS = 5  # quintiles
GROSS_TARGET = 1.0  # |long| + |short| as a multiple of capital (0.5 per leg)
PER_NAME_CAP = 0.02  # max |weight|; excess DROPPED, not renormalized
MIN_SECTOR_NAMES = 5  # a sector needs >= this many eligible names to bucket
REBALANCE_DAYS = 21  # MONTHLY

# ── costs (mirrors qualfactor headline) ──────────────────────────────────────
SLIPPAGE_BPS = 5.0
BORROW_BPS_HEADLINE = 50.0

# ── walk-forward geometry (mirrors qualfactor) ───────────────────────────────
TRAIN_DAYS = 252
EMBARGO_DAYS = 5
TEST_DAYS = 126
STEP_DAYS = 126

# ── reported diagnostic reference (NOT a gate here) ──────────────────────────
# qualfactor gates |aligned beta| < 0.15; here beta is only REPORTED so we can see
# whether CbOP is genuinely market-neutral (hidden short-beta leak was our #1 historical
# failure mode). No pass/fail is applied in this exploratory run.
BETA_REFERENCE_ABS = 0.15
