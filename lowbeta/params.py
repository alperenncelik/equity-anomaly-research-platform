"""lowbeta/params.py — PRE-REGISTERED parameters and pass/fail thresholds for
the H1 (sector-neutral Betting-Against-Beta) hypothesis.

REGISTRATION RULE (the point of this file): every constant below is fixed at
commit time, BEFORE the first backtest run of this hypothesis, per
docs/hypothesis-proposals-2026-07.md. Improving the implementation and
re-testing against the SAME bars is legitimate; moving any bar after seeing a
result is not. If a constant must change for a *code-correctness* reason, the
change is committed with the reason and the log records both values.

DATA-WINDOW RULE (pre-registered, resolves before the first run):
    The backtest window is the LONGEST span the Polygon plan serves for the
    universe, as measured by scripts/probe_polygon_history.py, run BEFORE the
    first backtest and committed to results/. If the plan serves < 2022-01-01,
    the program's standard 2022-01-01 start applies. The window is then fixed
    for the life of the hypothesis.
"""

from __future__ import annotations

# ── signal construction (fixed; not part of any grid) ────────────────────────
BETA_SHRINK_W = 0.6  # beta* = W * beta_hat + (1 - W) * 1.0  (Vasicek/FP-style)
MIN_OBS_FRAC = 0.8  # a name needs >= this fraction of non-NaN return pairs
MARKET_TICKER = "SPY"

# ── portfolio construction (fixed) ────────────────────────────────────────────
REBALANCE_DAYS = 21  # trading days between rebalances
GROSS_TARGET = 2.0  # |long| + |short| as a multiple of capital, before caps
PER_NAME_CAP = 0.02  # max |weight| per name (fraction of capital); excess is
#                      dropped, NOT renormalized (conservative under-gross)
MIN_SECTOR_NAMES = 5  # a sector needs >= this many eligible names to trade

# ── costs (headline + pre-registered stress columns) ─────────────────────────
BORROW_BPS_HEADLINE = 50.0  # flat annual borrow haircut on live short notional
BORROW_BPS_STRESS = 300.0  # reported alongside; NOT a selectable knob
SLIPPAGE_STRESS_BPS = 10.0  # verdict must ALSO pass with slippage doubled to this

# ── walk-forward geometry (fixed) ─────────────────────────────────────────────
TRAIN_DAYS = 252
TEST_DAYS = 126
STEP_DAYS = 126
EMBARGO_DAYS = 5  # purge/embargo rows between IS end and OOS start

# ── the grid (tiny + fixed; IS picks by net Sharpe, OOS judges) ───────────────
DEFAULT_GRID: list[dict] = [
    {"beta_window": bw, "n_buckets": nb}
    for bw in (126, 252)  # trailing days for beta estimation
    for nb in (5, 3)  # quintiles / terciles within sector
]

# The PRIMARY combo: used for the full-period regime diagnostic (nothing is
# fitted there — it is declared here, independent of what any fold selects).
PRIMARY_COMBO: dict = {"beta_window": 252, "n_buckets": 5}

# ── PRE-REGISTERED verdict thresholds (do not move) ──────────────────────────
# (direction, threshold). ">" = actual must exceed; "<=" = |actual| at most.
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
MAX_DD_BOUND = 0.15  # stitched-OOS net max drawdown (magnitude)
BETA_GATE_ABS = 0.15  # |aligned point-in-time beta vs SPY| must be < this

# Regime gate (the §6/§7 lesson, now a PRE-REGISTERED pass bar): evaluated on
# the FULL-PERIOD book run with PRIMARY_COMBO (declared above, nothing fitted).
BEAR_LEG_START = "2022-01-03"  # the 2022 bear leg (S&P peak-to-trough window)
BEAR_LEG_END = "2022-10-14"
REGIME_GATE_ALL_WEATHER = 0.0  # bear-leg net Sharpe >= 0.0  → "all-weather GO"
REGIME_GATE_CONDITIONAL = -0.5  # in [-0.5, 0.0)             → "conditional GO"
#                                 below -0.5                 → NO-GO (no salvage)

# Stopping rule (pre-committed): if the stitched-OOS verdict fails, ONE
# pre-declared robustness table (the stress columns above) is reported and the
# verdict stands. No sweeps, no new windows, no re-runs.
