"""peadmc/params.py -- PRE-REGISTERED parameters and pass/fail thresholds for C2, small/mid-cap
PEAD in the PIT tier2/3 tail (docs/hypothesis-proposals-2026-07b.md). Registered as program
family test #11 (results/test_ledger.json); DSR trial count N=11 at registration.

REGISTRATION RULE (the point of this file): every constant below is fixed at commit time, BEFORE
the first backtest run of this hypothesis. Improving the implementation and re-testing against
the SAME bars is legitimate; moving any bar after seeing a result is not. A code-correctness
change is committed with its reason and both values recorded.

THE HYPOTHESIS IS ADVERSARIAL, NOT "is there drift" (there is -- Ball & Brown 1968; Bernard &
Thomas 1989/1990). It is: does ANY construction survive a REALISTIC, ADV-participation-capped
cost model in the illiquid tail where the drift is strongest? The honest counter-cite is the
crux: Chordia, Goyal, Sadka, Sadka & Shivakumar (2009) -- PEAD is concentrated in the most
illiquid names and is LARGELY ELIMINATED by realistic costs (an illiquidity premium). C2
confirms-or-refutes exactly this on our data; the GROSS-to-NET gap IS the finding.

HEADLINE = HEDGED-LONG (long positive-surprise + a beta-1 SPY short; NO borrow on the alpha
leg) -- the honest deployable form, fixed NOW. The dollar-neutral and market-neutral-short
variants are PRE-DECLARED SECONDARIES, reported never headline, with borrow disclosed as
UNMODELLED reality (tier2/3 HTB spikes, buy-in). Only the hedged-long form can earn a clean GO.

PRICING (methods addendum d): TOTAL-RETURN is PRIMARY; split_only is a pre-declared SECONDARY
cross-check, never selected on.
"""

from __future__ import annotations

# -- universe (episode-keyed PIT membership; no look-ahead) --------------------
UNIVERSE_SNAPSHOT_DIR = "data/universes"  # pituniverse/membership.py gate (load_tiers)
UNIVERSE_TIERS = (2, 3)  # PIT tier2/3 -- the small/mid-cap tail where PEAD is documented strongest
WINDOW_START = "2015-01-01"
# FULL 2015-2026 window: the tier2/3 earnings-depth audit (results/eodhd_earnings_tier23_audit.json)
# cleared the >= 70% actual+estimate coverage floor in EVERY year, so no year is trimmed at
# registration (the coverage-floor rule fired and found nothing to cut).
WINDOW_END = "2026-06-30"

# -- pricing (methods addendum d) ----------------------------------------------
PRICE_ADJUSTMENT_PRIMARY = "total_return"
PRICE_ADJUSTMENT_SECONDARY = "split_only"  # reported cross-check only

# -- signal (fixed; the section-3/4 PEAD signal on tier2/3) --------------------
# Standardized earnings surprise from EODHD (actual_eps vs consensus_eps), reusing peadbt/. Long
# positive-surprise / short negative-surprise, entered at the post-announcement close
# (peadbt/events entry semantics: BeforeMarket -> report-date close, AfterMarket -> next close),
# held the drift horizon. Total-return closes.
MARKET_TICKER = "SPY"  # the beta-1 hedge leg (hedged-long headline)

# -- the grid (4 combos, fixed; IS picks by net Sharpe, OOS judges) -------------
# CONSTRUCTION IS FIXED to the hedged-long headline and LEAVES the grid; the grid varies only the
# holding horizon and the surprise threshold. The two secondaries are reported OUTSIDE the grid.
HOLD_GRID = (40, 60)  # drift horizon in trading days
SURPRISE_THRESHOLD_GRID = (0.0, 0.05)  # minimum |standardized surprise| to trade
DEFAULT_GRID: list[dict] = [
    {"hold": h, "threshold": t} for h in HOLD_GRID for t in SURPRISE_THRESHOLD_GRID
]
# PRIMARY combo: the regime gate, the gross-of-cost diagnostic, and the coverage diagnostic run
# here (declared, independent of what any fold selects; REPORTED, never selected on).
PRIMARY_COMBO: dict = {"hold": 40, "threshold": 0.0}

# -- portfolio construction (HEADLINE fixed NOW; secondaries reported-only) -----
CONSTRUCTION_HEADLINE = (
    "hedged_long"  # long positive-surprise + beta-1 SPY short (no borrow on alpha)
)
CONSTRUCTION_SECONDARIES = (
    "dollar_neutral",
    "short_hedged",
)  # reported; borrow UNMODELLED, never headline
NOTIONAL_PCT = 0.01  # per-name gross before the ADV participation cap
# AMENDMENT (2026-07-03, director-approved, post first run; both values recorded): the original
# registration omitted a gross cap, mirroring peadbt's uncapped default (pead_max_gross_exposure
# = None). On the ~80k-event tier2/3 universe that produced ~8x UNINTENDED leverage (~820
# concurrent 1% positions), so the reported magnitudes were a leverage artifact. A deployable
# hedged-long book is FULLY INVESTED, not levered, so each side's gross is capped at 1.0x capital
# via first-come headroom sizing (an event that would exceed the cap is sized down / skipped as
# gross_cap_full). This does NOT move any verdict bar (Sharpe>0.3 etc. unchanged) and the NO-GO
# stands (gross-of-cost was already negative). Was: uncapped (None) -> now: 1.0.
MAX_GROSS_EXPOSURE = 1.0  # per-side gross ceiling as a multiple of capital (fully invested)

# -- ADV-based cost model (the POINT of C2; NET-of-this is what the bars judge) -
# Per side: cost = half_spread(tier) + IMPACT_K_BPS * sqrt(participation),
#           participation = order$ / ADV$,   ADV$ = trailing-ADV_WINDOW_DAYS median dollar volume.
ADV_WINDOW_DAYS = 21  # trailing median dollar volume (from the universe volume data)
ADV_PARTICIPATION_CAP = (
    0.10  # p_max: a weight exceeding 10% of ADV$ is SIZED DOWN; capacity disclosed
)
HALF_SPREAD_BPS = {1: 5.0, 2: 15.0, 3: 40.0}  # per-tier estimate (quoted spreads unavailable)
IMPACT_K_BPS = 10.0  # square-root (Almgren-style) impact coefficient, fixed before the run
SPREAD_STRESS_MULT = 2.0  # the reported stress column doubles the spread AND the impact k
IMPACT_STRESS_MULT = 2.0
BORROW_BPS_HEADLINE = (
    50.0  # flat annual borrow on short notional (secondaries only; hedged-long has none)
)
BORROW_BPS_STRESS = 300.0  # reported; tier2/3 borrow is UNMODELLED reality (disclosed), not a knob

# -- walk-forward geometry (fixed) ---------------------------------------------
TRAIN_DAYS = 252
EMBARGO_DAYS = 5  # purge/embargo rows between IS end and OOS start
TEST_DAYS = 126
STEP_DAYS = 126
# Entry-date fold attribution: an event belongs to the fold of its ENTRY date; its full hold is
# attributed there (no double-counting across folds), as in sections 3-4.

# -- PRE-REGISTERED verdict thresholds (do not move; evaluated NET of ADV costs) -
THRESHOLDS: dict[str, tuple[str, float]] = {
    "net_sharpe": (">", 0.3),
    "profit_factor": (">", 1.05),
    "pct_positive_windows": (">", 60.0),
}
MAX_DD_BOUND = 0.15  # stitched-OOS net max drawdown (magnitude)
BETA_GATE_ABS = 0.15  # |aligned point-in-time beta vs SPY| must be < this (GATE, not a target)

# -- DSR anti-p-hacking gate (results/test_ledger.json, dsr-rule.md) -----------
DSR_TRIAL_COUNT_N = 11  # trial count at THIS registration (C2 is the 11th registered family)
DSR_GO_THRESHOLD = 0.95  # a GO additionally requires DSR >= this at N = DSR_TRIAL_COUNT_N

# -- regime gate for the PRIMARY 2015-2026 window (per-window; declared now) ----
# All-weather label requires SPY-below-200dMA-days net Sharpe >= this on the full-period
# PRIMARY_COMBO book. Calendar legs REPORTED; crash_2020 is LOW-N -- reported, never a sole
# basis. Below the gate -> NO-GO, no filter salvage (section 7 precedent).
REGIME_GATE_SPY_BELOW_200MA = 0.0
BEAR_LEGS: dict[str, tuple[str, str]] = {
    "q4_2018": ("2018-10-01", "2018-12-24"),
    "crash_2020": ("2020-02-19", "2020-03-23"),
    "bear_2022": ("2022-01-03", "2022-10-14"),
}
LOW_N_LEGS = ("crash_2020",)

# -- pre-declared diagnostics (REPORTED, never selected on) --------------------
#   (a) GROSS-of-cost curve alongside the net curve -- the size of the gross-to-net gap IS the
#       finding (Chordia et al. crux: is the drift capturable after realistic costs?).
#   (b) the two construction SECONDARIES (dollar-neutral, market-neutral-short + SPY hedge),
#       reported with the 300 bps borrow stress AND an explicit "borrow UNMODELLED" caveat.
#   (c) EVENTS-PER-LISTED-NAME-QUARTER COVERAGE (added to the registration record): the count of
#       usable earnings events divided by the number of listed PIT tier2/3 name-quarters, per
#       year -- the tier2/3 earnings-density diagnostic that bounds how much of the drift the
#       feed can even see. REPORTED, never selected on.

# -- registration prerequisite (satisfied) -------------------------------------
# results/eodhd_earnings_tier23_audit.json (100-name tier2/3 sample, 2015-2026): every year
# clears the 70% actual+estimate floor (85-98%), report_date 100% every year, timing 73-96%.
# No year trimmed -> the full 2015-2026 window above is what the DSR and the bars judge.

# Stopping rule (pre-committed): one run per hypothesis per window; if the stitched-OOS verdict
# fails, the pre-declared stress/diagnostic tables above are reported and the verdict stands. No
# sweeps, no new windows, no re-runs. A variant that is GO gross but NO-GO net is recorded NO-GO.
