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

## 7. Sharadar re-test scope (when budget allows)

Informed by the 2026-07-16 exploratory findings (research log, 2026-07-16 addendum;
`results/cashprof_{coverage_preflight_full_clean,exploratory_2015plus,op_robustness_2015plus}.json`).
When Sharadar SF1 (1998-2026, full survivorship-free fundamentals) is available, re-test
**THREE** signals in the same registered harness -- not OP alone:

1. **FULL CbOP** -- cash-based operating profitability with the **complete** working-capital
   accrual set (change in prepaid expenses, current **and** long-term deferred revenue, and
   accrued expenses) that EODHD structurally lacked (those fields are always null in EODHD, so
   the 2015+ study could only run a reduced 3-component core CbOP). CbOP's EODHD failure (raw OP
   net Sharpe +0.52 collapsing to core-CbOP -0.09) may therefore be an **incomplete-data
   artifact**, not a real signal failure. **Full CbOP is the genuinely unresolved question and
   the primary thing Sharadar uniquely enables** -- it is the reason to buy the data at all.
2. **Raw OP** -- OP = Revenue - COGS - SGA + R&D, deflated by average assets (section 1).
3. **GP** -- the frozen gross-profitability comparator, for continuity with the registered Q1
   test.

### 7.1 Purpose: this is NOT a hunt for a flattering long-history Sharpe

All three signals were strong in **2015-2020** and **decayed to ~0 post-2020** in the EODHD
study (sub-period Sharpe A -> B: raw OP +1.58 -> +0.04, GP +1.28 -> -0.33, core CbOP +0.76 ->
-0.46). A long **1998-2026** sample would therefore **flatter a signal that is already dead
live**, blending a rich 1998-2019 premium with a decayed 2020+ regime into an attractive
aggregate -- and could manufacture a **false-positive "GO"** on a premium that no longer pays.

> **The GO decision hinges on RECENT (post-2020) out-of-sample performance, NOT the long-history
> aggregate.** A strong full-sample 1998-2026 Sharpe that is carried by 1998-2019 and is ~0 in
> 2021-2026 is a NO-GO, exactly as the 2015+ study already read raw OP's headline 0.52 as
> one-sub-period. The powered test must report the post-2020 sub-period as the decision cut and
> weight it accordingly; the long history is context, not the verdict.

### 7.2 The two questions Sharadar should answer

- **(a) Is the 2021-2026 decay REAL alpha loss, or partly an EODHD recent-data-quality
  artifact?** Sharadar's cleaner recent fundamentals disambiguate: if the same post-2020 decay
  reproduces on Sharadar 2021-2026, it is real (crowding / post-publication decay) and confirms
  the standing "profitability is harvested at our scale" conclusion; if the recent Sharpe
  recovers materially on cleaner data, part of the decay was an EODHD data-quality artifact and
  the live read (including the GP paper forward-test) should be reassessed.
- **(b) How do these signals behave in the 2000 and 2008 bears?** These are regimes the program
  has **never** tested (the PIT universe starts 2015-06-30; 2000/2008 were always reported
  out-of-range, never fabricated). Sharadar 1998-2026 is the first chance to see whether
  profitability books are all-weather or break in a dot-com / GFC drawdown -- an all-weather
  requirement no EODHD-era test could evaluate.

### 7.3 Status

This scope does **not** change the DRAFT / UNREGISTERED status of this document. It creates no
`params.py` and does not touch `results/test_ledger.json`. **Formal registration (a frozen
`params.py` + a ledger increment) still happens ONLY immediately before the powered run**, with
the post-2020 sub-period pre-declared as the decision cut per section 7.1. Given the 2026-07-16
decay finding, this re-test is currently **deprioritized** and gated on Sharadar budget; it is
recorded here so the scope is fixed in advance and not rationalized after seeing the data.

**Update (2026-07-17) -- the decisive question is now answered off-ledger; Sharadar
DEPRIORITIZED.** Section 7.2 question (a) -- is the post-2020 decay real alpha loss or an EODHD
recent-data-quality artifact -- has been answered **without buying Sharadar**, via an off-ledger
data-quality forensics diagnostic (`results/eodhd_fundamentals_quality_2015plus.json`): EODHD's
recent fundamentals are **cleaner, not degraded** (A vs B real-filing 90.4% -> 99.5%, OP-input
88.2% -> 97.2%). So the decay is very likely **real**, and Sharadar's remaining value is
**historical-premium confirmation only (question (b): 2000/2008 regimes)** -- which is NOT
decision-relevant when the recent edge is already dead. **Sharadar is therefore not justified for
the current decision; buy it ONLY if a future live deployment needs clean ongoing fundamentals
data, not to adjudicate the decayed 2015+ signal.** DRAFT / UNREGISTERED status unchanged; ledger
and `params.py` untouched.

---

*Draft only. Nothing here registers a trial, creates a `params.py`, or touches the ledger.*
