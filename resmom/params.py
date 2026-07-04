"""resmom/params.py -- PRE-REGISTERED parameters and pass/fail thresholds for
the H2 (sector-neutral, dollar-neutral idiosyncratic/residual momentum)
hypothesis of docs/hypothesis-proposals-2026-07.md.

REGISTRATION RULE (the point of this file): every constant below is fixed at
commit time, BEFORE the first backtest run of this hypothesis. Improving the
implementation and re-testing against the SAME bars is legitimate; moving any
bar after seeing a result is not. If a constant must change for a
*code-correctness* reason, the change is committed with the reason and the log
records both values.

DATA-WINDOW RULE (already resolved for this hypothesis): the window was
registered by scripts/probe_polygon_history.py BEFORE the first lowbeta run
(results/polygon_history_probe.json): the plan serves 2022-01-03 onward, so
the registered start is 2022-01-01 (the program standard). The same registered
window applies here; it is not re-measured and not movable.

FORMATION NOTATION (fixed semantics, declared before any run): a combo
"A-B" uses the residuals of calendar months t-A .. t-B INCLUSIVE, where month
t-k is the k-th block of MONTH_DAYS trading days counted back from the
rebalance row t (month t-1 = the most recent MONTH_DAYS rows ending at t).
In window rows (window length = RESID_WINDOW, last row = t):
    rows [W - A*MONTH_DAYS, W - (B-1)*MONTH_DAYS)      (0-indexed, half-open)
So "12-2" = the 231 rows ending MONTH_DAYS before t (skips the most recent
month, the standard Blitz-Huij-Martens form) and "6-1" = the 126 rows ending
at t (no skip -- the shorter, no-gap alternative).
"""

from __future__ import annotations

# -- signal construction (fixed; not part of any grid) ------------------------
# Residual convention (fixed, declared before any run): e_t = r_t - b_mkt *
# mkt_t - b_sec * sec_t with OLS betas fit WITH an intercept, but the
# intercept NOT subtracted from the residual (Blitz-Huij-Martens: the residual
# keeps the alpha). Subtracting it would make full-window residuals sum to ~0
# and mechanically turn the near-window-spanning formation block into a
# short-term reversal signal (see resmom/signal.py docstring).
RESID_WINDOW = 252  # trailing days regressed on SPY + ex-self sector index
MONTH_DAYS = 21  # trading days per "month" block in the formation window
MIN_OBS_FRAC = 0.8  # a name needs >= this fraction of usable rows (regression
#                     window AND formation window), else excluded, never guessed
MARKET_TICKER = "SPY"

# -- portfolio construction (fixed) --------------------------------------------
REBALANCE_DAYS = 21  # trading days between rebalances
GROSS_TARGET = 2.0  # |long| + |short| as a multiple of capital, before caps
PER_NAME_CAP = 0.02  # max |weight| per name; excess is dropped, NOT
#                      renormalized (conservative under-gross)
MIN_SECTOR_NAMES = 5  # a sector needs >= this many eligible names to trade
# DOLLAR-NEUTRAL legs (this is the deliberate difference from lowbeta/: no
# beta scaling): each leg's gross = GROSS_TARGET / 2, equal-weighted names.

# -- costs (headline + pre-registered stress columns) --------------------------
BORROW_BPS_HEADLINE = 50.0  # flat annual borrow haircut on live short notional
BORROW_BPS_STRESS = 300.0  # reported alongside; NOT a selectable knob
SLIPPAGE_STRESS_BPS = 10.0  # verdict must ALSO pass with slippage doubled

# -- walk-forward geometry (fixed) ----------------------------------------------
TRAIN_DAYS = 252
TEST_DAYS = 126
STEP_DAYS = 126
EMBARGO_DAYS = 5  # purge/embargo rows between IS end and OOS start

# -- the grid (4 combos, fixed; IS picks by net Sharpe, OOS judges) -------------
DEFAULT_GRID: list[dict] = [
    {"form_start_m": fs, "form_end_m": fe, "n_buckets": nb}
    for (fs, fe) in ((12, 2), (6, 1))  # formation months (see notation above)
    for nb in (5, 3)  # quintiles / terciles within sector
]

# The PRIMARY combo: used for the full-period regime diagnostic and the raw
# (non-residualized) momentum diagnostic (declared here, independent of what
# any fold selects; diagnostics are REPORTED, never selected on).
PRIMARY_COMBO: dict = {"form_start_m": 12, "form_end_m": 2, "n_buckets": 5}

# -- PRE-REGISTERED verdict thresholds (do not move) ---------------------------
# (direction, threshold). ">" = actual must exceed; "abs<" = |actual| below.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
MAX_DD_BOUND = 0.15  # stitched-OOS net max drawdown (magnitude)
BETA_GATE_ABS = 0.15  # |aligned point-in-time beta vs SPY| must be < this
WORST_MONTH_MIN = -0.08  # momentum-crash tripwire: worst single OOS calendar
#                          month (stitched net) must be STRICTLY ABOVE this

# Regime gate (identical bounds to lowbeta): evaluated on the FULL-PERIOD book
# run with PRIMARY_COMBO (declared above, nothing fitted).
BEAR_LEG_START = "2022-01-03"  # the 2022 bear leg (S&P peak-to-trough window)
BEAR_LEG_END = "2022-10-14"
REGIME_GATE_ALL_WEATHER = 0.0  # bear-leg net Sharpe >= 0.0  -> "all-weather GO"
REGIME_GATE_CONDITIONAL = -0.5  # in [-0.5, 0.0)             -> "conditional GO"
#                                 below -0.5                 -> NO-GO (no salvage)

# Construction-bias diagnostics (the H1 lesson; REPORTED, never selected on):
#   (a) the same book on RAW (non-residualized) momentum with PRIMARY_COMBO --
#       if raw beats residual, the residualization thesis is wrong even if the
#       bars pass;
#   (b) the per-fold aligned-beta table, flagged if the sign is constant
#       across folds (H1's ex-ante hedge leaked one-directionally).

# Stopping rule (pre-committed): if the stitched-OOS verdict fails, the
# pre-declared stress/diagnostic tables above are reported and the verdict
# stands. No sweeps, no new windows, no re-runs.
