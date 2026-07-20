# cashprof/ -- Cash-Based Operating Profitability (CbOP), EXPLORATORY

An **off-ledger sanity check** of a CbOP factor (Ball, Gerakos, Linnainmaa &
Nikolaev 2016) on the 2015+ survivorship-free sample. Purpose: decide whether the
signal is **alive and genuinely market-neutral** *before* spending on Sharadar for a
powered, registered test.

**This is NOT a registered trial.** No frozen registered `params.py`, nothing touches
`results/test_ledger.json`, the trial ledger is **not** incremented, and there is **no
GO/NO-GO/DSR gate** (`EXPLORATORY = True`, `REGISTERED = False` in `params.py`). A
powered CbOP test would be a separate, registered effort on a richer fundamentals source.

`cashprof/` is OFFLINE / dev-only (never imported by the scheduler or live pipeline). It
**mirrors** the FROZEN `qualfactor/` GP harness for comparability but **copies** the
minimal logic rather than importing from or modifying `qualfactor/` (which stays
untouched).

## The binding data risk: run the coverage preflight FIRST

CbOP needs the working-capital-accrual flow items (receivables, inventory, payables,
deferred revenue, accrued expenses, ...). Several of these are frequently **absent** from
EODHD's Yahoo-normalized schema (folded into `otherCurrentLiab`). If they are thin, the
accrual adjustment collapses toward raw operating profitability and CbOP is not
meaningfully implementable on EODHD -- **the preflight alone may be the deliverable.**

```
python scripts/cashprof_coverage_preflight.py --json results/cashprof_coverage_preflight.json
```

Needs `EODHD_API_KEY` (fetches fundamentals; caches to
`data/cashprof_preflight_fundamentals.json` so re-runs are warm). It reports, over the
2015+ PIT universe: per-field availability, the fraction of name-quarters that are
CbOP-computable, the **actual** EODHD Income_Statement / Balance_Sheet quarterly keys
seen (`raw_keys_seen`, which confirms the candidate-key mapping against live data), and a
plain-English verdict (implementable / not-on-EODHD / uncertain-due-to-coverage). No
fabrication: an absent line item is counted missing; if the endpoint returns nothing the
report says so.

## Candidate EODHD key mapping (confirm via the preflight's `raw_keys_seen`)

| CbOP input | EODHD candidate key(s) | Expectation |
|---|---|---|
| SG&A | `sellingGeneralAdministrative` | likely present |
| R&D | `researchDevelopment` | likely present |
| net receivables | `netReceivables` | likely present |
| inventory | `inventory` | likely present |
| accounts payable | `accountsPayable` | likely present |
| deferred revenue (LT) | `deferredLongTermLiab` | likely present |
| prepaid expenses | `prepaidExpenses` | likely **absent** (folded into other) |
| accrued expenses | `accruedExpenses`, `accountsPayableAndAccruedExpense` | likely **absent** |
| deferred revenue (current) | `deferredRevenue` | likely **absent** |

Per Ball et al. (2016), an absent component's YoY change is **zero-filled** and counted in
the coverage diagnostic.

## Signal

```
OP   = Revenue - COGS - (SG&A - R&D)                                  # SG&A net of R&D
CbOP = OP - dReceivables - dInventory - dPrepaid
            + dDeferredRevenue + dPayables + dAccruedExpenses         # all YoY (t vs t-4)
score = CbOP / avg(TotalAssets_t, TotalAssets_{t-4})                  # deflated
```

Long top quintile / short bottom quintile, dollar- + sector-neutral, PIT-lagged via
`fundpanel`, over the survivorship-free `pituniverse` membership.

## Status (updated 2026-07-18)

Phase-2 **RAN** (still exploratory / off-ledger; the ledger is untouched, N stays 12). The
preflight gate, the `portfolio.py` + `engine.py` construction (copied qualfactor incl. the
PIT-correct aligned market beta), the quarterly expanding walk-forward folds,
`cashprof/robustness.py` (daily-row sub-period gate), and
`scripts/{run_cashprof,run_op_robustness,run_cashprof_investment}.py` are all built, tested,
and executed on the 2015+ EODHD sample.

**Findings (exploratory, 2015+):**
- **Core CbOP = NOT alive** -- net Sharpe **-0.09** (aligned |beta| 0.03). EODHD lacks three
  current working-capital components, so only a 3-component "core" CbOP was testable; the
  reduced accrual adjustment injected noise rather than cleaning it (the reverse of Ball et al.).
- **Raw OP** was the strongest thing in the study -- full-sample net Sharpe **0.52**, clean
  market-neutral -- but it is **DECAYED**: sub-period A (<=2020) Sharpe **1.58** -> sub-period B
  (>=2021) **0.04**. GP behaves the same (0.19 full-sample; sub-A **1.28** -> sub-B **-0.33**).
  The daily profitability cross-section is harvested at our scale post-2020, not a live edge.
- **Investment / asset-growth (FF5 CMA)** follow-up: standalone **NOT alive** (net Sharpe
  **-0.35**) and **counter-cyclical** to profitability (spread corr **-0.29**) -- weak 2015-20,
  recovered 2021-26. Neither profitability nor value is an all-weather STANDALONE edge in our
  universe; each is a regime-conditional bet a single-bear sample cannot validate.
- **Data-quality forensics** (2026-07-17): EODHD's recent fundamentals are cleaner, not degraded
  (A->B real-filing 90.4% -> 99.5%, OP-input 88.2% -> 97.2%), so the post-2020 decay is likely
  REAL alpha loss -- **Sharadar is deprioritized**.

**Evidence (committed, all `"exploratory": true, "registered": false`):**
`results/cashprof_coverage_preflight_full_clean.json`, `results/cashprof_exploratory_2015plus.json`,
`results/cashprof_op_robustness_2015plus.json`, `results/cashprof_investment_2015plus.json`,
`results/cashprof_investment_robustness_2015plus.json`, and
`results/eodhd_fundamentals_quality_2015plus.json`. **Narrative:** the **2026-07-16** and
**2026-07-17** addenda in [`../docs/research/edge-research-log.md`](../docs/research/edge-research-log.md)
and the dated notes in [`../docs/research/RESEARCH_SUMMARY.md`](../docs/research/RESEARCH_SUMMARY.md).

**Reproduce:** `python scripts/run_cashprof.py --json results/cashprof_exploratory_2015plus.json`;
`python scripts/run_op_robustness.py --phase2 results/cashprof_exploratory_2015plus.json --json results/cashprof_op_robustness_2015plus.json`;
`python scripts/run_cashprof_investment.py --json results/cashprof_investment_2015plus.json --robustness-json results/cashprof_investment_robustness_2015plus.json`.

## Files

| File | Purpose |
|---|---|
| `params.py` | Exploratory constants (mirrors qualfactor conventions; NOT registered). |
| `signal.py` | Pure OP / CbOP / (asset-growth) deflated-score arithmetic. |
| `coverage.py` | Pure per-field coverage + CbOP-computable counting. |
| `portfolio.py` | Copied dollar- + sector-neutral quintile construction + z-score (+ winsorize). |
| `folds.py` | Quarterly expanding walk-forward geometry. |
| `scorers.py` | Per-strategy score fns (core/secondary CbOP, raw OP, GP-import, investment). |
| `engine.py` | PIT backtester: quintile L/S, quarterly rebalance, aligned beta on identical rows. |
| `diagnostics.py` | Per-run OP/accrual coverage, zero-fill + filing-lag diagnostics. |
| `robustness.py` | Daily-row sub-period (A/B/2022) partition + reconciliation guard. |
| `dataquality.py` | EODHD fundamentals data-quality forensics (2015-20 vs 2021-26). |
| `scripts/cashprof_coverage_preflight.py` | The coverage preflight (network; the gate). |
| `scripts/run_cashprof.py` | Phase-2 CbOP / OP / GP side-by-side run (network). |
| `scripts/run_op_robustness.py` | Raw-OP sub-period + 2022 robustness (network). |
| `scripts/run_cashprof_investment.py` | Investment (asset-growth / CMA) factor run (network). |
| `scripts/eodhd_fundamentals_quality.py` | Data-quality forensics run (network). |
