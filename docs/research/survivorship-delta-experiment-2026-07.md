# Survivorship-delta experiment -- pre-registration (2026-07-03)

**Status: PRE-REGISTERED. Committed BEFORE any run. This is program family test #9 under the
Deflated-Sharpe anti-p-hacking rule ([`dsr-rule.md`](dsr-rule.md),
[`../results/test_ledger.json`](../../results/test_ledger.json)); registering it increments the
trial count to N = 9. A GO verdict requires DSR >= 0.95. No result is produced here.**

## Thesis (one line)

Before investing in any new signal on the PIT universe, MEASURE whether removing survivorship
bias changes the verdict of the program's best-understood book (PEAD-short) -- a cheap,
decisive test of whether "expand where edges can live" is even the right lever.

## Why this, why now

- Six families + two replications (sections 1-11) produced zero all-weather survivors; the
  persistent failure mode was bull-conditionality, not signal absence.
- The two capabilities the PIT universe adds -- **delisted names** (survivorship) and
  **breadth** (tiers 2-3) -- are so far UNMEASURED. Spending on new hypotheses before
  measuring the lever is how programs p-hack themselves.
- **PEAD-short is the right probe:** best-understood, the program's only near-survivor, and
  its SHORT leg is the most survivorship-sensitive book we have -- the current-name universe
  is, by our own disclosure, "missing its worst names." If survivorship matters anywhere, it
  matters most here. A clean null here is strong evidence; a clean positive is a green light.

## Design: a controlled comparison that ISOLATES survivorship

One strategy, one config, one pricing, one set of bars -- the ONLY variable is the tradeable
universe.

- **Strategy:** PEAD-short, market-neutral (SPY-hedged), hold 40 headline / hold 60 reported,
  surprise threshold 0.0, borrow 50 bps -- the section-4 / section-10 config, UNCHANGED.
- **Pricing:** EODHD split_only (unchanged; via the per-name warmer).
- **Bars:** `peadbt/walkforward.py` THRESHOLDS, unchanged (net Sharpe > 0.3, PF > 1.05,
  %pos > 60, maxDD <= 25%).
- **Windows (R4, unchanged):** PRIMARY 2015-01-01..2021-12-31 (strictly unseen); SECONDARY
  2015-01-01..2026-06-30 (diagnostic only).

Arms (universe is the sole difference):

| arm | universe | role |
|---|---|---|
| **S** (survivorship-FREE) | PIT tier1 (top-500 by trailing-63d median dollar volume each quarter, **delisted included**) | treatment |
| **B** (survivorship-BIASED) | identical PIT tier1 ranking, **restricted to names still listed at data end (2026-06-30)** | control |
| **C** (reference) | section-10 current-name S&P universe (`data/statarb_universe.txt`) -- already recorded | method check |
| **D** (breadth, diagnostic) | PIT tier1+2+3 (~3000, survivorship-free) | secondary |

- **PRIMARY MEASUREMENT = the survivorship delta = Arm S minus Arm B.** Same ranking, window,
  pricing, bars; the sole difference is whether the eventually-delisted names are in the pool.
  This isolates survivorship cleanly (Arm B imposes exactly the bias a current-name universe
  has, using the same construction as Arm S).
- **Arm C** checks that the dollar-volume ranking method itself does not change the conclusion
  vs S&P membership (i.e., Arm S vs C should agree in direction if the method is neutral).
- **Arm D** tests breadth, and is never the headline.

## PIT membership gate + delisting (execution semantics, pre-registered)

- An earnings event on date d is tradeable in an arm iff the name is a member of that arm's
  snapshot **effective for the quarter containing d** (snapshot dated Q is effective for Q+1;
  `results/universe_manifest.json` + `data/universes/{Q}.json`). No look-ahead.
- Arm B snapshots are derived from the committed PIT snapshots by dropping delisted-flagged
  names (0 API calls).
- Delisting handling per [`../pituniverse/params.py`](../../pituniverse/params.py): a position
  whose name delists mid-hold exits at the last available close; proceeds unavailable, never
  fabricated. Bias direction is CONSERVATIVE for a short-loser book on collapses (it forgoes
  the final drop to ~0, understating the short's gain) -- see guardrails.

## Pre-registered metrics

Per arm and window: the pre-registered PEAD-short verdict (net Sharpe, PF, %pos, maxDD,
aligned beta) + the R4 regime buckets (SPY-below-200dMA gate, 2018Q4 and 2020-crash legs).
PLUS survivorship-channel instrumentation:

- number of SHORT events on names that eventually delisted, and their P&L contribution (the
  "worst names" the current-name universe omits);
- the SHORT-leg vs LONG-leg net-Sharpe deltas reported separately (survivorship should move
  the SHORT leg most).

## Pre-registered decision rules (the point of pre-registration)

Let `dS = netSharpe(Arm S) - netSharpe(Arm B)` on the PRIMARY window, headline
(market-neutral, hold 40).

- **IMMATERIAL:** `|dS| < 0.3` AND no verdict sign-flip -> survivorship is NOT the lever for
  PEAD-short; the large-cap null generalizes; **deprioritize** universe expansion for this
  book. (A real, useful negative result -- it saves the program from a dead direction.)
- **MATERIAL & short-driven:** `dS >= +0.3` (or a sign-flip toward GO) AND the improvement is
  concentrated in the short leg / delisted-name events -> survivorship WAS hiding short
  opportunity; **green-light** a full PIT short-side research program (each test under DSR).
- **MATERIAL & negative:** `dS <= -0.3` -> the current-name results were survivorship-
  FLATTERED; even more damning for deployability. Record and stop.
- Any GO-looking verdict in ANY arm must additionally clear **DSR >= 0.95 (N = 9)**. The
  survivorship delta is a MEASUREMENT; it does not by itself earn a deployment GO.

## Guardrails (or we relearn our own lessons)

- **PRIMARY (unseen 2015-2021) governs.** SECONDARY never upgrades a primary result; the
  low-n 2020 crash leg is never a sole basis.
- **Delisting handling cuts both ways.** Exit-at-last-close is CONSERVATIVE on realized gains
  for a short-loser book (it forgoes the final collapse to ~0), so a measured short
  improvement UNDERSTATES the gross survivorship benefit. But the DEPLOYABLE benefit is
  FLATTERED by unmodeled distressed-name financing (borrow far above 50 bps, buy-in,
  no-locate). Therefore a short improvement MUST survive the pre-registered 300 bps borrow
  stress and be read gross of real distressed financing.
- **Costs scale with tier.** Arm D (tiers 2-3) must be net of realistic per-tier
  slippage/borrow; a tier-3 edge that dies on costs is not an edge (the program's repeated
  lesson).
- **No sweeps:** one run per arm per window.

## Stopping rule

One run per arm per window. On completion: report the delta table + regime buckets + DSR +
survivorship-channel instrumentation, apply the decision rules above, and stop. No re-runs,
no new windows, no threshold moves.

## What EXECUTION requires (NOT done in this memo)

1. A **PIT-membership gate** in the peadbt harness (event tradeable iff the name is in the
   effective quarterly snapshot). Additive; built + tested network-free BEFORE the run.
2. **Arm B** (survivor-only) snapshots derived from the committed PIT snapshots (0 API calls).
3. **Prices:** EODHD split_only for the union of arm members; the per-name warmer already
   covers the tier-1 large caps -- any incremental fetch (tiers 2-3 for Arm D) is estimated
   and confirmed BEFORE fetching, per the standing quota rule.

Registration artifacts: this memo + the `results/test_ledger.json` increment to N = 9. Bars
unchanged. No result is produced here.
