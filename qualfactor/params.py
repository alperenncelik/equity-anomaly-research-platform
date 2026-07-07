"""qualfactor/params.py -- PRE-REGISTERED parameters and pass/fail thresholds for the
gross-profitability quality cross-section (Novy-Marx 2013). Registered as program family
test #12 (results/test_ledger.json); DSR trial count N=12 at registration.

REGISTRATION RULE (the point of this file): every constant below is fixed at commit time,
BEFORE the first backtest run of this hypothesis, and is byte-identical forever after.
Improving the implementation and re-testing against the SAME bars is legitimate; moving any
bar after seeing a result is not. A code-correctness change is committed with its reason and
both values recorded.

HYPOTHESIS (fixed): Novy-Marx (2013) -- gross profitability predicts the cross-section of
equity returns. Per name, point-in-time:
    GP = (total_revenue - cost_of_revenue) / total_assets
sourced from fundpanel.as_of so each value is lagged to its filing_date (look-ahead-free).
LONG the top quintile (HIGH GP), SHORT the bottom quintile (LOW GP).

WHY THIS IS NOT A RE-TREAD of a prior family test: the SORT is a FUNDAMENTAL ratio (gross
profitability), not price volatility (C1/section 13), market beta (H1/section 8), or momentum
(H2/section 9). Construction is DOLLAR-neutral + SECTOR-neutral with NO beta scaling (the exact
mechanism that leaked short-market in section 8); |aligned beta| < BETA_GATE_ABS is a PASS/FAIL
GATE, not a target.

PIT INTEGRITY (the whole point of Phase A):
  * fundamentals come ONLY from fundpanel.as_of(ticker, date) -- each value lagged to its
    filing_date (or the labelled period_end+lag proxy), never a restated latest snapshot;
  * a name contributes ONLY while it is a real pituniverse member at that date, so no
    post-delisting phantom quarter (e.g. the probe's BBBY quarters dated after delisting)
    can enter;
  * aligned beta is recomputed PIT-correctly -- point-in-time SPY on IDENTICAL panel rows,
    NOT positionally zipped de-phased series (RESEARCH_SUMMARY finding #1, which once faked
    beta ~ 0).

WINDOW: the survivorship-free pituniverse membership spans 2015-06-30..2026-06-30 (45 quarterly
snapshots); the tradable window is 2015-01-01..2026-06-30. It spans the 2018-Q4, 2020-COVID and
2022 bears. It does NOT reach 2000 or 2008 -- those are OUT OF the PIT-universe range and are
reported as unavailable, never fabricated.

PRICING (methods addendum d): TOTAL-RETURN is PRIMARY (a quality book's dividend treatment
matters); split_only is a pre-declared SECONDARY cross-check, never selected on.
"""

from __future__ import annotations

# -- universe (episode-keyed PIT membership; no look-ahead) --------------------
UNIVERSE_SNAPSHOT_DIR = "data/universes"  # pituniverse/membership.py gate
UNIVERSE_TIERS = (1, 2)  # PIT tier1+2 (top ~1500 by dollar volume), survivorship-free
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"  # bounded by pituniverse membership depth (2015+)

# -- pricing (methods addendum d) ----------------------------------------------
PRICE_ADJUSTMENT_PRIMARY = "total_return"
PRICE_ADJUSTMENT_SECONDARY = "split_only"  # reported cross-check only

# -- factor (fixed; computed OURSELVES, never the provider gross_profit) --------
MARKET_TICKER = "SPY"
# GP = (total_revenue - cost_of_revenue) / total_assets, from fundpanel.as_of(ticker, date).
# DATA HYGIENE (committed, motivated by the depth probe): a name is rankable at date t ONLY if
# its as-of quarter has total_revenue, cost_of_revenue AND total_assets all present, with
# cost_of_revenue > 0 and total_assets > 0. This DROPS the older quarters where COGS is null and
# the provider's gross_profit == revenue fallback would fabricate GP == revenue/assets. We never
# read the provider gross_profit. Unavailable -> dropped, never imputed.
REQUIRE_POSITIVE_COGS = True  # cost_of_revenue present AND > 0
REQUIRE_POSITIVE_ASSETS = True  # total_assets present AND > 0
# A quarter lacking a real filing_date is anchored by fundpanel at period_end +
# config.fundamentals_reporting_lag_days (=90, labelled is_proxy). The HEADLINE INCLUDES those
# proxy-lagged rows (the fundamentals values are real; only the knowable-date is proxied, at a
# conservative 90d > the ~45d 10-Q deadline, so no look-ahead). A real-filing-date-only variant
# is a REPORTED diagnostic (never selected on).
INCLUDE_PROXY_LAGGED_ROWS = True

# -- portfolio construction (fixed; DOLLAR- + SECTOR-neutral, NO beta scaling) --
N_BUCKETS = 5  # quintiles (the paper's sort)
GROSS_TARGET = 1.0  # |long| + |short| as a multiple of capital (0.5 per leg), conservative
PER_NAME_CAP = 0.02  # max |weight| per name; excess dropped, NOT renormalized
MIN_SECTOR_NAMES = 5  # a sector needs >= this many eligible names to trade
REBALANCE_DAYS = 21  # MONTHLY rebalance
# Within each sector: LONG top quintile (HIGH GP) / SHORT bottom quintile (LOW GP), equal-weight,
# each leg gross = GROSS_TARGET / 2 (dollar-neutral). Sector = EODHD GICS snapshot (non-PIT
# caveat; sector=None excluded). No beta scaling -- deliberately, unlike lowbeta/ (section 8).

# -- the grid (fixed factor -> a SINGLE combo; IS picks nothing tunable) --------
DEFAULT_GRID: list[dict] = [{"n_buckets": N_BUCKETS}]
PRIMARY_COMBO: dict = {"n_buckets": N_BUCKETS}

# -- costs (headline + pre-registered stress columns) --------------------------
SLIPPAGE_BPS = 5.0  # per side (liquid tier1+2)
SLIPPAGE_STRESS_BPS = 10.0  # verdict must ALSO be reported with slippage doubled
BORROW_BPS_HEADLINE = 50.0  # flat annual borrow haircut on short notional
BORROW_BPS_STRESS = 300.0  # reported alongside; not a selectable knob

# -- walk-forward geometry (fixed; statarb.generate_folds) ---------------------
TRAIN_DAYS = 252
EMBARGO_DAYS = 5  # purge/embargo rows between IS end and OOS start
TEST_DAYS = 126
STEP_DAYS = 126

# -- PRE-REGISTERED verdict thresholds (do not move) ---------------------------
# The program's DSR-era standard bar set. (direction, threshold); ">" = actual must exceed.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
MAX_DD_BOUND = 0.15  # stitched-OOS net max drawdown (magnitude)
BETA_GATE_ABS = 0.15  # |aligned point-in-time beta vs SPY| must be < this (GATE, not target)

# -- DSR anti-p-hacking gate (results/test_ledger.json, dsr-rule.md) -----------
DSR_TRIAL_COUNT_N = 12  # trial count at THIS registration (ledger next_registration = 12)
DSR_GO_THRESHOLD = 0.95  # a GO additionally requires DSR >= this at N = DSR_TRIAL_COUNT_N

# -- all-weather legs the 2015-2026 window ACTUALLY spans (reported) -----------
# Reported, never selected on. 2000 and 2008 are OUT OF RANGE (pituniverse starts 2015) and are
# reported as unavailable -- never fabricated. crash_2020 is LOW-N (reported, never a sole basis).
REGIME_GATE_SPY_BELOW_200MA = 0.0  # all-weather label: SPY<200dMA-days net Sharpe >= this
BEAR_LEGS: dict[str, tuple[str, str]] = {
    "q4_2018": ("2018-10-01", "2018-12-24"),
    "crash_2020": ("2020-02-19", "2020-03-23"),
    "bear_2022": ("2022-01-03", "2022-10-14"),
}
LOW_N_LEGS = ("crash_2020",)

# -- pre-declared diagnostics (REPORTED, never selected on) --------------------
#   (a) real-filing-date-only (exclude proxy-lagged rows) vs the headline;
#   (b) the same book WITHOUT sector neutrality;
#   (c) split_only pricing cross-check (PRICE_ADJUSTMENT_SECONDARY).
# Gross AND net curves are ALWAYS reported (the gross-to-net gap is disclosed).

# Stopping rule (pre-committed): if the stitched-OOS verdict fails ANY bar, the pre-declared
# stress/diagnostic tables above are reported and the verdict STANDS. No sweeps, no new windows,
# no re-runs, no bar-moving.
