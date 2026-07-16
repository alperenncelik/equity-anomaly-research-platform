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

## Status

- **Built + tested (network-free):** connector CbOP extraction, `signal.py` (OP/CbOP
  arithmetic, YoY zero-fill, deflation), `coverage.py` (per-field + computable counting),
  `params.py`, and `scripts/cashprof_coverage_preflight.py`.
- **Deferred (phase 2, after coverage is confirmed alive):** `portfolio.py` +
  `engine.py` (copied qualfactor construction incl. PIT-correct aligned market beta),
  walk-forward folds, and `scripts/run_cashprof.py` -- which will run CbOP / raw-OP / GP
  side-by-side in the same folds and write `results/cashprof_exploratory_2015plus.json`
  (`"exploratory": true, "registered": false`) with net Sharpe, profit factor, %positive
  windows, max drawdown, aligned |beta|, skew, kurtosis, and turnover for each.

## Files

| File | Purpose |
|---|---|
| `params.py` | Exploratory constants (mirrors qualfactor conventions; NOT registered). |
| `signal.py` | Pure OP / CbOP / deflated-score arithmetic. |
| `coverage.py` | Pure per-field coverage + CbOP-computable counting. |
| `scripts/cashprof_coverage_preflight.py` | The coverage preflight (network; the gate). |
