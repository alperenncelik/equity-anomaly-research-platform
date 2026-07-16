# DRAFT pre-registration -- powered Operating-Profitability (OP) test

> **STATUS: DRAFT / UNREGISTERED.** This is a proposal document, **not** a registered
> trial. **No `params.py` exists or is created for it, `results/test_ledger.json` is
> untouched, the trial count is NOT incremented, and no DSR / GO-NO-GO decision is made
> here.** Formal registration -- committing a byte-frozen `params.py` **before the first
> run** and incrementing the ledger -- happens **only immediately before the powered run**,
> per house law (`docs/research/dsr-rule.md`). Until then nothing below is binding.

## 0. Why this proposal

An exploratory, off-ledger study (`cashprof/`, phase 2) found a raw operating-profitability
long/short book with net Sharpe ~0.52 and aligned |beta| ~0.014 over the **2015+** EODHD
survivorship-free sample, and a sub-period/2022-regime robustness gate
(`scripts/run_op_robustness.py`) to judge whether that is robust or a lucky-sample artifact.
Because **2015+ has already been seen**, any bar below is **informed-by-exploratory** and is
set **conservatively to a pre-existing anchor (GP's registered bars), deliberately NOT tuned
to the 0.52 exploratory number.** The powered test's value is out-of-sample history
(1998-2014) the exploratory study never touched.

## 1. Exact OP signal definition (frozen at registration, copied not re-typed)

Per company-quarter, from PIT-lagged fundamentals (real `filing_date` where available, else
the labelled period-end+lag proxy; proxy proportion reported, not selected on):

```
OP_t   = Revenue_t - COGS_t - (SGA_t - R&D_t)      # = Revenue - COGS - SGA + R&D
```

Rules (identical to the exploratory `cashprof/signal.py`): missing quarterly **SGA -> 0**;
missing **R&D -> 0**; **Revenue and COGS are NOT zero-filled** (OP undefined if either is
missing). Deflator:

```
AverageAssets_t = (TotalAssets_t + TotalAssets_{t-4}) / 2      # reject if missing/non-finite/<=0
RawOP_t         = OP_t / AverageAssets_t
```

Cross-sectional **z-score** within the rebalance-date PIT-eligible universe (no winsorization),
**long top quintile / short bottom quintile**. (The powered test evaluates raw OP; core CbOP
and GP remain context comparators, exactly as in the exploratory study.)

## 2. Proposed universe + neutralization

- **Data:** Sharadar SF1 fundamentals + SEP prices, **1998-01-01 to the run date**,
  survivorship-free (delisted names included), point-in-time. If Sharadar is unavailable, an
  extended survivorship-free universe with equivalent PIT fundamentals; **not** EODHD 2015+
  (that is the seen exploratory sample).
- **Universe gate:** episode-keyed PIT membership (as in `pituniverse/`), a liquidity/size
  floor to be fixed at registration (proposed: a top-N-by-ADV or a market-cap floor matching
  the GP test's tier1+2 spirit).
- **Neutralization:** **dollar-neutral** (each leg gross = GROSS_TARGET/2, per-name cap,
  excess dropped -- the frozen `target_weights` construction) and **sector-neutral** (GICS,
  quintiles within sector). **Market beta is REPORTED and gated, never fitted**: aligned
  book-vs-benchmark beta computed on **identical panel rows** (the phase-2/qualfactor
  method). Hidden short-beta leak was the program's #1 historical failure mode.

## 3. Proposed walk-forward geometry

Anchored to the **registered GP test** (`qualfactor/params.py`) for comparability:
expanding/rolling walk-forward, **TRAIN_DAYS=252, EMBARGO_DAYS=5, TEST_DAYS=126,
STEP_DAYS=126**, total-return pricing, monthly (or quarterly) rebalance. The exploratory
study used an expanding **quarterly** geometry (>=12 training quarters); the registration
will fix ONE geometry before the run and not change it after. Signal construction and
normalization for any test window use only information available as of that rebalance date.

## 4. Proposed pass/fail bars (conservative; anchored, NOT tuned to 0.52)

Copied from GP's **registered** bars so OP is judged on the same yardstick as the family's
one registered quality test -- **deliberately below the 0.52 exploratory Sharpe**:

| Bar | Proposed value | Anchor |
|---|---|---|
| Net Sharpe (stitched OOS) | `> 0.30` | GP registered `THRESHOLDS.net_sharpe` |
| Profit factor | `> 1.05` | GP registered `THRESHOLDS.profit_factor` |
| % positive OOS windows | `> 60%` | GP registered `THRESHOLDS.pct_positive_windows` |
| Max drawdown | `<= 0.15` | GP registered `MAX_DD_BOUND` |
| Aligned \|beta\| gate | `< 0.15` | GP registered `BETA_GATE_ABS` |

Rationale: these are **informed-by-exploratory** (2015+ seen) and therefore set to a
pre-existing conservative anchor rather than to the observed 0.52; a genuinely powered OP
signal on 1998-2026 should clear GP's bars comfortably, and setting them at GP's level avoids
overfitting the bar to the exploratory point estimate. The robustness gate's descriptive
findings (sub-period A/B stability, 2022 behaviour) inform expectations but do **not** set
registered bars.

## 5. DSR consideration at the then-current trial count

At registration the trial ledger increments to the **then-current N** (currently 12 registered
family tests; the OP test would be N=13 or higher if other trials register first). A GO requires
**DSR >= 0.95** at that N (`docs/research/dsr-rule.md`), computed from the stitched OOS Sharpe,
its skew/kurtosis, and the trial count -- so the more trials the program has run, the higher the
raw Sharpe must be to survive deflation. The exploratory 0.52 is **not** DSR-adjusted and carries
no registration weight. The DSR is computed **only** in the registered powered run, never here.

## 6. Reproduce plan (for the eventual registered run)

1. Register: commit `<factor>/params.py` (frozen) + increment `results/test_ledger.json`
   **before** the first run.
2. Build the survivorship-free Sharadar panel (fundamentals + total-return prices) and PIT
   membership for 1998-2026.
3. Run the OP book through the frozen engine (a registered clone of the `cashprof` engine, or
   the shared `qualfactor`-family walk-forward) with the geometry in section 3.
4. Emit the registered result JSON with the pre-committed bars, the aligned-beta-on-identical-
   rows diagnostic, the proxy-lag diagnostic, and the DSR at the registered N.
5. Report the pre-declared tables and STOP on the first result -- no sweeps, no re-runs
   (stopping rules are binding).

---

*Draft only. Nothing here registers a trial, creates a `params.py`, or touches the ledger.*
