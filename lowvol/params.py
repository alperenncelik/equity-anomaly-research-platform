"""lowvol/params.py -- PRE-REGISTERED parameters and pass/fail thresholds for C1 / H1b, the
defensive low-VOLATILITY cross-section (docs/hypothesis-proposals-2026-07b.md). Registered as
program family test #10 (results/test_ledger.json); DSR trial count N=10 at registration.

REGISTRATION RULE (the point of this file): every constant below is fixed at commit time,
BEFORE the first backtest run of this hypothesis. Improving the implementation and re-testing
against the SAME bars is legitimate; moving any bar after seeing a result is not. A
code-correctness change is committed with its reason and both values recorded.

WHY THIS IS NOT SECTION 8 (BAB / H1), restated so the bars can't drift into a re-tread:
  * SORT VARIABLE: TOTAL realized volatility (this file), NOT market beta.
  * CONSTRUCTION: DOLLAR-neutral, equal-weight, NO shrunk-beta leg scaling -- the exact
    mechanism that leaked short-market in section 8. Ex-ante beta-neutrality is NOT
    engineered; |aligned beta| < BETA_GATE_ABS is a PASS/FAIL GATE, not a target.
  * UNIVERSE / WINDOW: episode-keyed PIT tier1+2 (survivorship-free), 2015-2026 (three bears),
    not 455 current-name large caps over one bear.

PRICING (methods addendum d): TOTAL-RETURN is PRIMARY for this NEW hypothesis; split_only is a
pre-declared SECONDARY cross-check, never selected on.
"""

from __future__ import annotations

# -- universe (episode-keyed PIT membership; no look-ahead) --------------------
UNIVERSE_SNAPSHOT_DIR = "data/universes"  # pituniverse/membership.py gate
UNIVERSE_TIERS = (1, 2)  # PIT tier1+2 (top-1500 by dollar volume)
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"

# -- pricing (methods addendum d) ----------------------------------------------
PRICE_ADJUSTMENT_PRIMARY = "total_return"
PRICE_ADJUSTMENT_SECONDARY = "split_only"  # reported cross-check only

# -- signal (fixed) ------------------------------------------------------------
# Realized vol = annualized std-dev of trailing VOL_WINDOW daily total-return simple returns.
# PRIMARY SORT = TOTAL realized volatility only (the only sort in the grid). The idiosyncratic
# -vol variant (std-dev of residuals on SPY + ex-self equal-weight same-sector index, as in
# resmom/) is a REPORTED-ONLY diagnostic, run once at PRIMARY_COMBO, never selected on.
MARKET_TICKER = "SPY"
MIN_OBS_FRAC = 0.8  # a name needs >= this fraction of usable returns in the vol window
VOL_WINDOWS = (63, 252)  # trailing trading days for realized vol (grid dimension)

# -- portfolio construction (fixed; DOLLAR-neutral, NO beta scaling) -----------
N_BUCKETS_GRID = (5, 3)  # quintile / tercile within sector
GROSS_TARGET = 2.0  # |long| + |short| as a multiple of capital, before caps
PER_NAME_CAP = 0.01  # max |weight| per name; excess dropped, NOT renormalized
MIN_SECTOR_NAMES = 5  # a sector needs >= this many eligible names to trade
REBALANCE_DAYS = 21
# Within each sector: LONG bottom bucket (low vol) / SHORT top bucket (high vol), equal-weight,
# each leg gross = GROSS_TARGET / 2 (dollar-neutral). Sector = EODHD snapshot (non-PIT caveat;
# sector=None excluded). No beta scaling -- deliberately, unlike lowbeta/ (section 8).

# -- the grid (4 combos, fixed; IS picks by net Sharpe, OOS judges) -------------
DEFAULT_GRID: list[dict] = [
    {"vol_window": vw, "n_buckets": nb} for vw in VOL_WINDOWS for nb in N_BUCKETS_GRID
]
# The PRIMARY combo: full-period regime diagnostic + the idio-vol / no-sector / beta-scaled
# diagnostics run here (declared, independent of what any fold selects; REPORTED, never
# selected on).
PRIMARY_COMBO: dict = {"vol_window": 252, "n_buckets": 5}

# -- costs (headline + pre-registered stress columns) --------------------------
SLIPPAGE_BPS = 5.0  # per side (liquid tier1+2)
SLIPPAGE_STRESS_BPS = 10.0  # verdict must ALSO pass with slippage doubled
BORROW_BPS_HEADLINE = 50.0  # flat annual borrow haircut on short notional
BORROW_BPS_STRESS = 300.0  # reported alongside; not a selectable knob
# ADV participation cap (applies even in liquid names): a target weight exceeding this fraction
# of trailing-21d median dollar volume is SIZED DOWN to the cap; capped capacity disclosed.
ADV_PARTICIPATION_CAP = 0.10
HALF_SPREAD_BPS = {1: 5.0, 2: 15.0}  # per-tier estimate (quoted spreads unavailable)
IMPACT_K_BPS = 10.0  # square-root impact: extra bps = IMPACT_K_BPS * sqrt(participation)

# -- walk-forward geometry (fixed) ---------------------------------------------
TRAIN_DAYS = 252
EMBARGO_DAYS = 5  # purge/embargo rows between IS end and OOS start
TEST_DAYS = 126
STEP_DAYS = 126

# -- PRE-REGISTERED verdict thresholds (do not move) ---------------------------
# (direction, threshold). ">" = actual must exceed.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
MAX_DD_BOUND = 0.15  # stitched-OOS net max drawdown (magnitude)
BETA_GATE_ABS = 0.15  # |aligned point-in-time beta vs SPY| must be < this (RETAINED as a GATE)

# -- DSR anti-p-hacking gate (results/test_ledger.json, dsr-rule.md) -----------
DSR_TRIAL_COUNT_N = 10  # trial count at THIS registration
DSR_GO_THRESHOLD = 0.95  # a GO additionally requires DSR >= this at N = DSR_TRIAL_COUNT_N

# -- regime gate for the PRIMARY 2015-2026 window (per-window; declared now) ----
# All-weather label requires SPY-below-200dMA-days net Sharpe >= this on the full-period
# PRIMARY_COMBO book (nothing fitted). Calendar legs REPORTED; crash_2020 is LOW-N -- reported,
# never a sole basis. Below the gate -> NO-GO, no filter salvage (section 7 precedent).
REGIME_GATE_SPY_BELOW_200MA = 0.0
BEAR_LEGS: dict[str, tuple[str, str]] = {
    "q4_2018": ("2018-10-01", "2018-12-24"),
    "crash_2020": ("2020-02-19", "2020-03-23"),
    "bear_2022": ("2022-01-03", "2022-10-14"),
}
LOW_N_LEGS = ("crash_2020",)

# -- pre-declared diagnostics (REPORTED, never selected on) --------------------
#   (a) idiosyncratic-vol sort at PRIMARY_COMBO (vs the total-vol headline);
#   (b) the same book WITHOUT sector neutrality;
#   (c) the H1-style BETA-SCALED variant -- to demonstrate the section-8 leak is avoided by the
#       dollar-neutral choice.

# Stopping rule (pre-committed): if the stitched-OOS verdict fails, the pre-declared
# stress/diagnostic tables above are reported and the verdict stands. No sweeps, no new
# windows, no re-runs.
