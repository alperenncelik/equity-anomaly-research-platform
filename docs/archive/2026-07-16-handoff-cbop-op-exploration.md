# HANDOFF -- CbOP / raw-OP exploratory study (2026-07-16)

Handoff note for a new chat session. Read this, then continue from where we left off.
Discipline first: pre-registration, no fabrication, additive changes, `make test` +
`make lint` green, frozen research params byte-identical, `qualfactor/` untouched.

---

## 0) WHERE WE LEFT OFF (one sentence)

**CbOP is a NO on EODHD and raw operating profitability's edge is dead post-2020** (all of
its full-sample 0.52 net Sharpe came from 2015-2020); all of today's work -- an off-ledger
`cashprof/` research harness plus the earlier live-bot fixes -- is **committed locally, 19
commits ahead of `origin/main` (this handoff commit included), awaiting push + deploy at US
market close.**

---

## 1) PROJECT CONTEXT

Paper-first systematic trading platform + a pre-registered edge-research program (canonical
record: `docs/research/edge-research-log.md`, now with a 2026-07-16 exploratory addendum;
summary `docs/research/RESEARCH_SUMMARY.md`). Program state is unchanged: **12 completed
family tests, zero all-weather DSR-clearing survivors**; the closest near-miss is gross
profitability (GP, Q1 / section 15): clears all 5 headline bars but DSR 0.028 fails at N=12. The live
GP quality book runs as a **paper forward-test** (see the 2026-07-09 handoff, `main` tip was
`ca3b37a`). Today was an off-ledger attempt to find a mechanistically-distinct next edge
before spending on Sharadar.

---

## 2) WHAT WE DID TODAY (chronological)

### A) Consulted a 1T model (Kimi) for new hypotheses
Given GP as the near-miss, we asked for mechanistically-distinct ideas. Top pick:
**Cash-Based Operating Profitability (CbOP)**, Ball, Gerakos, Linnainmaa & Nikolaev (2016) --
operating profitability with working-capital accruals stripped out, claimed to *subsume* both
the profitability and accruals anomalies.

### B) Built `cashprof/` -- a NEW additive exploratory harness
Preflight -> signal -> portfolio/engine/folds -> run -> robustness gate. Reuses
`fundpanel`/`pituniverse`/`backtest`/`statarb`/`analytics`; **read-only import** of the frozen
`qualfactor.gross_profitability` for the GP comparator. `qualfactor/` byte-untouched;
`results/test_ledger.json` and every `params.py` untouched throughout. All outputs marked
`"exploratory": true, "registered": false`.

### C) Preflight-first coverage gate
`results/cashprof_coverage_preflight_full_clean.json`. EODHD fundamentals entitlement is fine
(163 quarters back to 1985, delisted included). Over **108,505** name-quarters (2015+), CbOP
computable **81.8%**. Core current-WC coverage: net receivables 93.1%, inventory 81.0%,
accounts payable 95.9%. **Structurally absent (always null) in EODHD:** prepaid_expenses,
deferred_revenue_current, accrued_expenses; deferred-revenue-long ~50%. So we tested a
**3-component core CbOP** (documented deviation from Ball et al.), zero-filling absent
components' changes.

### D) Phase-2 exploratory study, 2015+ (Finding 1)
`results/cashprof_exploratory_2015plus.json`. Dollar- + sector-neutral quintile, quarterly,
PIT-lagged, aligned-beta on identical rows, 34 folds. **core CbOP -0.09** (|beta| 0.03);
**raw OP +0.52** (|beta| 0.01); GP +0.19; CbOP-vs-OP corr 0.62, CbOP-vs-GP 0.66.
**FINDING 1: CbOP-on-EODHD = NO** -- the accrual adjustment DESTROYED the signal (raw OP 0.52
-> CbOP -0.09), the reverse of Ball et al.; the reduced EODHD version injects noise. Distinct
from OP/GP but dead.

### E) Pre-declared OP robustness gate (Finding 2, the decisive one)
`results/cashprof_op_robustness_2015plus.json`. Partitioned the phase-2 **daily** OOS rows by
fold `test_end`: A (<=2020-12-31), B (>=2021-01-01), 2022 bear (subset of B); a reconciliation
guard confirms the full-sample recap equals phase-2 within 1e-10. **FINDING 2: the
profitability cross-section has DECAYED post-2020.** Sub-A -> sub-B net Sharpe: raw OP
**+1.58 -> +0.04**, GP +1.28 -> -0.33, core CbOP +0.76 -> -0.46. The ">0 both halves" criterion
technically passed (0.04>0) but B is economically nil.

### F) Housekeeping fixes (committed)
- **Cache-poisoning fix** (`b8ba0f7`): the preflight no longer persists `[]` for every symbol
  on a keyless run (would overwrite a valid cache); regression-tested.
- **`run_cashprof` price-wiring fix** (`f4dfbb4` / `a644238`): dropped an invalid `settings=`
  kwarg from the `wrap_if_enabled(EODHDPriceProvider(...))` call.
- **`.env` cleanup** (local, not committed -- secrets never in git): tidied local keys.

---

## 3) FINDINGS + DECISIONS

- **(1) CbOP-on-EODHD = NO.** Distinct from OP/GP but dead; the 3-component EODHD reduction
  cannot reproduce Ball et al.'s cleaning.
- **(2) Raw OP is NOT a live lead.** Its 0.52 full-sample Sharpe was carried entirely by
  2015-2020 and is dead in the most recent, most decision-relevant OOS (2021-2026).
- **(3) Do NOT spend on Sharadar for OP / profitability.** A longer historical test would
  likely confirm a premium that is already dead live -- the worst kind of false positive.
- **(4) Corroborates the standing conclusion** that the daily US-equity profitability
  cross-section is harvested at our scale; the honest next step is a different data
  class/structure, not another profitability angle.
- **(5) DRAFT prereg exists but NOT pursued.** `docs/research/op-powered-test-DRAFT-prereg.md`
  is a DRAFT/unregistered proposal only; we are not funding it given the decay.
- **(6) Temper live-GP expectations.** The live GP paper forward-test runs in exactly this
  decayed regime; a small monthly gain is noise.
- **Lesson:** the robustness floor (">0") was too lenient; pre-commit an economically
  meaningful net-Sharpe floor next time. The preflight-first + robustness-gate discipline again
  prevented wasted spend.

---

## 4) CURRENT STATE

- **Research program:** 12 completed family tests, N=12, zero survivors. This CbOP/OP pass is
  **off-ledger** and did not change any of that.
- **Live bot:** GP quality book paper forward-test, idle between monthly rebalances (next
  first-trading-day rebalance). The earlier live-path fixes below are committed but **NOT yet
  deployed** to the server.
- **Repo:** `make test` + `make lint` green; `qualfactor/` byte-identical; ledger + every
  `params.py` untouched.

---

## 5) PENDING (push + deploy at US market close)

A batch of **19 local commits is ahead of `origin/main`** (this handoff commit included) and
awaiting **push + deploy**. Do it
at/after US market close so a rebuild never interrupts a live session. Deploy path (from the
Mac; server ops in the 2026-07-09 handoff, section 7): `rsync` the repo to
`/root/hedge_fund`, then `docker compose up -d --build app`.

**LIVE-PATH fixes (these change live behavior -- the reason a deploy is needed):**
- `49cc5ff` feat(health): cadence-aware pipeline staleness for the monthly gp book
- `4af8586` feat(config): cadence-aware monthly pipeline-staleness threshold
- `c4d934b` feat(risk): exempt the gp factor book from the per-name -8% stop-loss
- `67cb0c8` feat(config): per-strategy exemption list for the per-name stop-loss
- `293be22` feat(gp-live): attach a /why rationale to each GP signal
- `8b1fe1c` feat(why): render the GP rationale line in /why
- `b88f705` / `e53f4df` docs(archive): 2026-07-09 GP live handoff (+ server access section)

**OFFLINE research (not imported by the scheduler -- push for the record; deploy is a no-op
for these):**
- `6b5b5df` feat(eodhd): additively extract CbOP fundamentals inputs
- `966d5f3` feat(eodhd): raw fundamentals payload accessor for the CbOP preflight
- `5194b88` feat(cashprof): exploratory CbOP signal + coverage counting
- `271c8b7` feat(cashprof): CbOP EODHD coverage preflight + docs
- `d8929ce` feat(cashprof): add exploratory CbOP phase-2 study
- `b8ba0f7` fix(cashprof): prevent keyless preflight cache poisoning
- `a644238` / `f4dfbb4` fix(cashprof): drop invalid settings kwarg in run_cashprof price wiring
- `3153782` feat(cashprof): exploratory OP sub-period + 2022-regime robustness
- `b9e599f` docs(research): DRAFT unregistered pre-registration proposal for a powered OP test
- **plus this docs commit** (2026-07-16 findings + handoff), which also tracks the previously
  untracked `results/cashprof_op_robustness_2015plus.json` so the cited numbers trace to
  committed evidence.

Verify before pushing: `git status` clean, `git log --oneline origin/main..HEAD` shows the
expected set, `make test` + `make lint` green.

Other pending (unchanged from 2026-07-09): rotate API keys; optional Sharadar historical work
is **deprioritized** by today's decay finding.

---

## 6) KEY FACTS / DISCIPLINE

- Off-ledger means off-ledger: no `params.py`, no `results/test_ledger.json` edit, no DSR/GO-NO-GO.
- Every reported number traces to a committed `results/*.json` with a reproduce command.
- Additive only; `qualfactor/` byte-identical; prior research-log sections never edited (dated
  addenda only).
- No fabrication: absent EODHD line items are counted missing, never invented.

---

## 7) COMMANDS / KEY FILES

- Preflight: `python scripts/cashprof_coverage_preflight.py --json results/cashprof_coverage_preflight.json`
- Phase-2 study: `python scripts/run_cashprof.py --json results/cashprof_exploratory_2015plus.json`
- OP robustness: `python scripts/run_op_robustness.py --phase2 results/cashprof_exploratory_2015plus.json --json results/cashprof_op_robustness_2015plus.json`
- Harness: `cashprof/{signal,portfolio,folds,scorers,engine,diagnostics,robustness,coverage,params}.py`
- Research record: `docs/research/edge-research-log.md` (2026-07-16 addendum), `docs/research/RESEARCH_SUMMARY.md`
- DRAFT prereg (not pursued): `docs/research/op-powered-test-DRAFT-prereg.md`
- Server ops / access: see `docs/archive/2026-07-09-handoff-gp-live-forward-test.md` section 7.

---

## 8) CONTINUATION (2026-07-17)

- Ran the investment / asset-growth (FF5 CMA) factor -> standalone NO (full-sample net Sharpe
  -0.35), but distinct from profitability (corr vs OP -0.29) and **counter-cyclical**:
  profitability strong 2015-2020 / dead post-2020, conservative-investment weak 2015-2020 /
  recovered post-2020. Neither is an all-weather standalone edge -- each is a regime-conditional
  bet a single-bear sample cannot validate.
- Ran EODHD fundamentals **data-quality forensics** (off-ledger, free): recent data is CLEANER,
  not degraded (real-filing 90.4% -> 99.5%, OP-input 88.2% -> 97.2% A vs B). The "dirty lens"
  explanation for the decay is **refuted -> the decay is real alpha loss**.
- **Decisions:** Sharadar **DEPRIORITIZED** (recent data already clean; ~$80 not warranted for
  the decision). **Standalone fundamental-factor search CLOSED** (two counter-cyclical findings +
  the data-quality check: the daily fundamental cross-section is exhausted at our scale). GP live
  paper forward-test continues (tempered expectations). Next frontier = a different data class
  (microstructure / macro) -- infra projects gated on budget, deferred.
- Evidence + record: `results/{cashprof_investment_2015plus,cashprof_investment_robustness_2015plus,
  eodhd_fundamentals_quality_2015plus}.json`; `docs/research/edge-research-log.md` (2026-07-17
  addendum + data-quality sub-entry). All still committed LOCALLY, awaiting push + deploy at US
  market close.

---

## 9) CONTINUATION (2026-07-18)

New direction (event-driven, mechanistically distinct from the decayed slow cross-section):

- **Reduced multi-metric earnings-surprise (SUGP + SURGE) harness built** (commit `14bb446`,
  package `surprise/`). It reuses the `peadbt`/`peadmc` event harness + the REALISTIC ADV cost
  model. **EODHD's revenue-consensus coverage is 0%**, so the "multi-metric" composite reduces
  to the gross-profit surprise (**SUGP**) alone; the coverage diagnostic quantifies this -- it is
  the direct input to the "buy analyst-consensus data (FMP/Finnhub/IBES)?" decision. Reports
  gross vs NET (post-ADV-cost) metrics, daily-row A/B/2022 robustness, and the correlation vs a
  plain EPS-PEAD book.
- **Capability correction** (commit `7812d7e`): **Polygon's plan returns HTTP 403 for historical
  timeframes** ("Your plan doesn't include this data timeframe"), so historical backtests MUST be
  priced with EODHD (the live bot uses Polygon for recent data only). Consequently the intraday-
  microstructure pivot is **infra AND recurring-data-cost gated** (a Polygon plan upgrade), not
  engineering-only. Recorded in the edge-research-log (correction under FINDING D) + RESEARCH_SUMMARY.
- **Multi-day resume design.** EODHD's ~100k-calls/day limit cannot cover the event-driven
  surprise run in one day, so a **durable-cache, quota-aware, resume-safe** design was added for
  PRICES (commit `6c53f51`, `surprise/pricecache.py`) and FUNDAMENTALS (commit `f0de6e8`,
  `surprise/fundcache.py`). Each: an on-disk cache with effectively-infinite TTL (historical
  as-of data never changes), an error guard so a 402/timeout/non-200 is NEVER cached as empty
  (poison), purge-on-start of empty/zero-length entries, bounded retry with exponential backoff,
  and a CLEAN progress-reporting exit on sustained failure -- so a rerun resumes and fetches only
  what is missing.

**STATUS: the SUGP run is IN PROGRESS** (not yet complete; no `results/surprise_reduced_h3_2015plus.json`
yet). Rerun daily -- after the midnight-GMT EODHD quota reset, on a stable connection -- until it
completes and writes the results JSON:

```
PYTHONPATH=. python scripts/run_surprise_reduced.py --json results/surprise_reduced_h3_2015plus.json
```

Each rerun serves cached prices/fundamentals and fetches only the remainder; a quota/outage stop
is clean (progress report, no crash).

**PENDING:**
- **Push the local commits.** `origin/main` is at `6c53f51`; **3 commits are unpushed** (this
  handoff included): `7812d7e` (capability correction), `f0de6e8` (fundamentals guard+purge), and
  this continuation. (`git status` = `main [ahead 3]` after this commit.)
- **Rotate the Telegram bot token.**
- **Rotate the EODHD key ONLY AFTER the SUGP run completes** -- rotating mid-run invalidates the
  in-flight fetches and breaks the cached multi-day resume.

---

**Continuation (2026-07-18): realized execution cost measured -> overnight lead closed,
execution-reduction started (EXPLORATORY / OFF-LEDGER; ledger stays N=12).** We measured our OWN
realized execution cost from 137 real fills of the live GP paper book (2026-07-09..07-14,
read-only). Only 105/137 filled at the 09:30 ET open, so the full-sample "vs open" (152 bps) is
intraday drift; on the at-open subset, one-way execution slippage is **median 56 bps / notional-
weighted 52 bps (LOWER BOUND), round-trip ~104 bps**. Our backtests assume 15.2 bps one-way ->
**reality ~3.4x more expensive**, and the overnight microstructure-lite signal's ~35 bps breakeven
is exceeded. Caveats: paper fills are SIMULATED (spread only, a lower bound) and this is OUR
execution style (pre-market DAY market orders at the open); honest claim = "does not survive OUR
CURRENT execution", not "effect not real". **Consequences:** (1) the overnight / microstructure-
lite lead is **CLOSED** -- the months-long intraday build is not justified; (2) high-turnover
backtests were flattered by the optimistic cost, retroactively **strengthening** the PEAD and
short-term-reversal NO-GOs; (3) a new **execution-cost-reduction effort is STARTED (not
concluded)** -- ~52 -> ~25 bps would lift every strategy and is directly measurable on the live GP
book (levers: trade away from the open, marketable limit orders, spread-aware name filtering). A
bug was found+fixed en route (runner used `EODHDClient`, which has no `get_bars_asof`, and a bare
`except` swallowed the error -> null refs for all 137; commit `acfbe20`). Evidence:
`results/live_fill_slippage.json` (`exploratory:true, registered:false`; its `git_commit` records
the pre-fix hash, regenerated via `--replay-fills`). Reproduce: `python scripts/run_fill_slippage.py
--json results/live_fill_slippage.json`. Recorded in the edge-research-log (2026-07-18 addendum) +
RESEARCH_SUMMARY.
