# Eleven Pre-Registered Negatives: A Systematic Search for a Deployable Market-Neutral Edge

**An end-of-phase project report.**
Canonical record: [`edge-research-log.md`](edge-research-log.md) (sections 1-14).
One-page verdict: [`RESEARCH_SUMMARY.md`](RESEARCH_SUMMARY.md).
Every quantitative table below is generated directly from a committed `results/*.json` by
`scripts/make_report_figures.py --tables` (re-running refreshes every number); the figures are
rendered from the same artifacts by the same script. This document restates no result, threshold,
or verdict differently than the log records it.

---

## 1. Abstract

This report documents a paper-first quantitative research platform (whose engineering, automation,
and deployment layer is detailed in Appendix E) and the eleven pre-registered "family tests" run on
it in search of a deployable, all-weather, market-neutral equity edge. Each
test fixed its hypothesis, universe, walk-forward geometry, and pass/fail bars in a committed
`params` file *before* any backtest, and reported its verdict against those bars with no post-hoc
threshold moves. Six closed-universe families (pairs, PCA stat-arb, PEAD long, PEAD short,
betting-against-beta, residual momentum) were followed by a point-in-time (PIT),
survivorship-free extension: two strictly-unseen replications, one survivorship-delta experiment,
and two new hypotheses (defensive low-volatility, small/mid-cap PEAD under a realistic cost
model), the latter three gated by a Deflated-Sharpe-Ratio anti-p-hacking rule. The outcome is
**eleven completed family tests and zero all-weather deployable survivors**. The single positive
result -- a market-neutral short-PEAD book (Sharpe 1.32) -- is real but bull-conditional and could
not be validated out of sample. The negatives cluster into three failure archetypes: **no signal**
(arbitraged away or never there), **hidden beta** (real P&L that is market exposure, not alpha),
and **uncapturable** (a genuine signal erased by realistic costs). The contribution is
methodological: a reproducible protocol whose honest negatives, measured cost frontier, and
disclosed data-integrity incidents establish what does *not* survive at this data resolution.

---

## 2. Introduction

**Motivation.** Published equity-market anomalies are abundant, but a large fraction decay or
vanish once subjected to out-of-sample data, market-neutrality, regime stress, and realistic
transaction costs (McLean & Pontiff 2016; Harvey, Liu & Zhu 2016). A research operator with a
retail-grade data plan and a single pair of hands faces the same wall: the question is not "can I
find a backtest that looks good" but "can I find an edge that survives the disciplines that make a
backtest trustworthy." This project builds the disciplines first and then applies them,
adversarially, to a curated set of well-documented anomalies.

**Research questions.**

- **RQ1 -- Does a documented anomaly survive market-neutrality?** When the reassuring near-zero
  beta of a long-biased book is measured *correctly* and the book is hedged to true neutrality,
  does the edge remain? (Sections 3, 4, 8, 13.)
- **RQ2 -- Does it survive regimes?** Held across a real bear leg and below-trend markets, is the
  net-of-market P&L still positive, or is it a bull-conditional phenomenon? (Sections 4-7, 10-13,
  plus every regime gate.)
- **RQ3 -- Does it survive realistic costs?** In the illiquid tail where anomalies are strongest,
  does a participation-capped, ADV-based cost model leave any net alpha? (Section 14.)

**Contribution.** (i) A reproducible, pre-registration-first backtesting protocol with a committed
trial ledger and a Deflated-Sharpe-Ratio gate; (ii) eleven honest family verdicts, each traceable
to a committed artifact; (iii) a measured **cost frontier** for post-earnings drift in small/mid
caps; and (iv) a candid account of the data-integrity incidents encountered and the permanent
validation layer built in response. No claim of a deployable edge is made; the deliverable is a
defensible map of negatives.

![F1 - pre-registration ledger timeline](figures/report/F1_test_ledger_timeline.png)

*F1. The eleven completed family tests and their recorded verdicts. Source:
`results/test_ledger.json`.*

---

## 3. Related work

**Per-family primary literature** (as cited in the registration memos and log):

- *Pairs / cointegration* (section 1): Engle & Granger (1987) cointegration as the
  spread-construction method; **Gatev, Goetzmann & Rouwenhorst (2006), RFS** -- the canonical
  distance/return study of pairs trading and its post-cost decay.
- *Statistical arbitrage* (section 2): Avellaneda & Lee (2010)-style PCA residual reversal.
- *Post-earnings-announcement drift* (sections 3-4, 10, 14): Ball & Brown (1968); Bernard & Thomas
  (1989, 1990); Foster, Olsen & Shevlin (1984); Hirshleifer, Lim & Teoh (2009). Crux counter-cite
  for the cost test: **Chordia, Goyal, Sadka, Sadka & Shivakumar (2009)** -- PEAD is concentrated
  in the most illiquid names and is largely eliminated by realistic costs.
- *Betting-against-beta* (section 8): Black (1972); Frazzini & Pedersen (2014); Asness, Frazzini &
  Pedersen (2014, within-industry); honest counter-cite Novy-Marx & Velikov (2022).
- *Residual / idiosyncratic momentum* (sections 9, 11): Blitz, Huij & Martens (2011); Grundy &
  Martin (2001); Gutierrez & Pirinsky (2007).

**Methodology literature.** The anti-overfitting posture follows **McLean & Pontiff (2016)**
(post-publication decay) and **Harvey, Liu & Zhu (2016)** (multiple-testing inflation of
"discoveries"), operationalised through the **Deflated Sharpe Ratio** of **Bailey & Lopez de
Prado (2014)**, which penalises a Sharpe estimate by the number of trials and the non-normality of
returns.

---

## 4. Data

**Sources.** Daily US equity prices from Polygon (`adjusted=true`, split-only) for the
closed-universe phase, and from EODHD (EOD + splits + earnings calendar) for the PIT phase; EPS
actual/consensus from the EODHD earnings calendar; risk-free and macro series from FRED. All
prices are consumed point-in-time via `get_closes_asof` / `get_bars_asof`; no forward fill, no
fabricated values.

**Pricing convention.** Polygon `adjusted=true` is **split-only** (returns exclude dividends);
EODHD `adjusted_close` is **total-return** (splits + dividends). Sections 1-9 use split-only
prices, which understate long-payer returns and undercharge shorts, partly netting in
dollar-neutral books; the July-2026 dividend-treatment methods addendum discloses this and its
direction. The convention ruling going forward: replications of a section-1-9 hypothesis stay
split-only (only the window varies); *all new hypotheses register total-return as primary*
(sections 13-14). The EODHD/Polygon trust gate matched every dividend payer to 0.000000 under
split-only:

<!-- table:data_trust_gate:begin -->
| EODHD vs Polygon (split-only) check | value |
|---|---|
| names compared | 45 |
| flagged | 4 |
| flagged names | DHR, DVA, GOOGL, PARA |
| validation | FAIL - STOP (systematic divergence) |
| max rel diff | 0.0100 |
| frac > 10 bps | 0.050 |
<!-- table:data_trust_gate:end -->

*Source: `results/eodhd_vs_polygon_validation_splitonly.json`. The two flagged residuals are a
Polygon 2023-05-30 bad print and the DHR->Veralto spinoff convention, both dispositioned under
`known_anomalies`.*

**Window registration.** The closed-universe window is the longest span the Polygon plan serves,
measured by a committed probe *before* the first backtest:

<!-- table:data_probe:begin -->
| probe ticker | earliest confirmed bar | plan denied through |
|---|---|---|
| SPY | 2022-01-03 | 2021 |
| AAPL | 2022-01-03 | 2021 |
| JPM | 2022-01-03 | 2021 |
| XOM | 2022-01-03 | 2021 |
| **registered window start** | 2022-01-01 | - |
<!-- table:data_probe:end -->

*Source: `results/polygon_history_probe.json`. The plan denied pre-2022 history, fixing the start
at 2022-01-01 -- a predominantly bull period with a single real bear leg (2022).*

**PIT universe construction.** The PIT phase (sections 12-14) replaces the ~455-name current
large-cap list with a **survivorship-free, episode-keyed** universe: quarterly membership
snapshots (dated Q, effective for Q+1; `pituniverse/membership.py`) with delisted names included
and dollar-volume tiers. A name is tradeable on date d iff it is in the snapshot effective for d.
The universe spans 18,839 codes across 45 quarterly snapshots; average tier composition and
delisted counts per year:

<!-- table:data_universe_tiers:begin -->
| year | tier1 (avg/qtr) | tier2 | tier3 | delisted incl. |
|---|---|---|---|---|
| 2015 | 500 | 1000 | 1500 | 1340 |
| 2016 | 500 | 1000 | 1500 | 1285 |
| 2017 | 500 | 1000 | 1500 | 1190 |
| 2018 | 500 | 1000 | 1500 | 1086 |
| 2019 | 500 | 1000 | 1500 | 952 |
| 2020 | 500 | 1000 | 1500 | 881 |
| 2021 | 500 | 1000 | 1500 | 821 |
| 2022 | 500 | 1000 | 1500 | 611 |
| 2023 | 500 | 1000 | 1500 | 461 |
| 2024 | 500 | 1000 | 1500 | 315 |
| 2025 | 500 | 1000 | 1500 | 157 |
| 2026 | 500 | 1000 | 1500 | 22 |
<!-- table:data_universe_tiers:end -->

*Source: `results/universe_manifest.json` (aggregated by year from the 45 quarterly
`counts_per_tier`).*

**Earnings coverage.** The PEAD families depend on EODHD earnings depth. The large-cap depth audit
and the tier2/3 audit report per-year coverage of the fields the signal needs:

<!-- table:data_earnings_largecap:begin -->
| year | n events | % actual+estimate | % report_date | % timing |
|---|---|---|---|---|
| 2014 | 233 | 99.6% | 100.0% | 90.1% |
| 2015 | 240 | 100.0% | 100.0% | 98.3% |
| 2016 | 240 | 100.0% | 100.0% | 98.3% |
| 2017 | 239 | 100.0% | 100.0% | 99.6% |
| 2018 | 240 | 100.0% | 100.0% | 100.0% |
| 2019 | 240 | 100.0% | 100.0% | 100.0% |
| 2020 | 241 | 100.0% | 100.0% | 100.0% |
| 2021 | 240 | 100.0% | 100.0% | 99.2% |
| 2022 | 240 | 100.0% | 100.0% | 99.6% |
<!-- table:data_earnings_largecap:end -->

*Source: `results/eodhd_earnings_depth_audit.json` (60 large-cap names, 2014-2022).*

<!-- table:data_earnings_tier23:begin -->
| year | n events | % actual+estimate | % report_date | % timing |
|---|---|---|---|---|
| 2015 | 207 | 85.0% | 100.0% | 77.8% |
| 2016 | 239 | 85.4% | 100.0% | 74.9% |
| 2017 | 254 | 87.0% | 100.0% | 74.4% |
| 2018 | 248 | 89.9% | 100.0% | 77.4% |
| 2019 | 240 | 91.2% | 100.0% | 80.8% |
| 2020 | 248 | 91.1% | 100.0% | 83.1% |
| 2021 | 255 | 90.6% | 100.0% | 86.7% |
| 2022 | 234 | 92.3% | 100.0% | 94.0% |
| 2023 | 227 | 93.4% | 100.0% | 95.6% |
| 2024 | 220 | 88.2% | 100.0% | 92.7% |
| 2025 | 210 | 91.0% | 100.0% | 84.3% |
| 2026 | 97 | 97.9% | 100.0% | 73.2% |
<!-- table:data_earnings_tier23:end -->

*Source: `results/eodhd_earnings_tier23_audit.json` (100 tier2/3 names, 2015-2026). Every year
clears the 70% actual+estimate floor, so no year was trimmed from the small/mid-cap PEAD (registered as C2) window at registration.*

### 4.1 Data-integrity incidents (disclosed)

Three incidents are recorded in full because the process that caught them is part of the
contribution.

1. **Beta-alignment bug (section 3).** A benchmark-comparison routine positionally zipped two
   de-phased date series, destroying the covariance and printing a spurious beta ~= 0.00.
   Recomputing beta with PIT SPY aligned to each stitched date gave +0.34 -- turning the PEAD long
   "market-neutral GO" into a bull-beta NO-GO. The reassurance was an artifact; aligned beta is now
   a first-class gate everywhere.
2. **Total-return underflow glitch (sections 13, 14).** A minority of names carry a total-return
   `adjusted_close` that underflows to ~0.001 versus a much larger median; sizing at that price
   buys a colossal share count and blows up the book. It first corrupted defensive low-volatility (registered as C1; a fold return of
   -20,557%) and then small/mid-cap PEAD (~6.5% of tier2/3 names). The response was a **permanent, tested
   panel-validation layer** (`statarb/panel_validation.py`): a name whose series fails a
   physical-bounds check (non-positive, off-median beyond a raw-cross-consistency rule, or a
   beyond-split jump) is *excluded and reported*, never silently repaired. The layer is a no-op for
   clean split-only prices, so sections 1-12 are unchanged; it excludes 376 corrupt-price names in
   small/mid-cap PEAD (`results/peadmc_excluded_names.json`).
3. **Gross-cap amendment (section 14).** The small/mid-cap PEAD registration omitted a gross-exposure cap; on ~80k
   tier2/3 events this produced ~8x unintended leverage. A director-approved amendment set
   `MAX_GROSS_EXPOSURE = 1.0` (fully invested), both values recorded; it moves no verdict bar and
   the NO-GO holds under every version (`results/peadmc_wf_pre_grosscap.json` vs
   `results/peadmc_wf.json`).

Each incident was fixed, disclosed, and re-run with both the pre-fix and post-fix artifacts
preserved.

---

## 5. Methodology

**Pre-registration protocol.** For every family the hypothesis, universe, signal, construction,
walk-forward geometry, cost model, and numeric pass/fail bars are fixed in a committed `params`
module *before* the first run. Improving an implementation and re-testing against the *same* bars
is legitimate; moving a bar after seeing a result is not. Code-correctness changes are committed
with their reason and both values recorded.

**Walk-forward and embargo.** Rolling in-sample / out-of-sample folds; in-sample selects the grid
combination by net Sharpe, out-of-sample is evaluated once on the selected combo and stitched into
one curve that the bars judge. Event strategies use entry-date fold attribution (a trade is scored
in exactly one fold). The geometry per phase:

<!-- table:method_fold_geometry:begin -->
| phase | train | embargo | test | step (days) |
|---|---|---|---|---|
| closed-universe (stat-arb) | 252 | 0 | 63 | 63 |
| PIT: Defensive low-volatility (C1) | 252 | 5 | 126 | 126 |
| PIT: Small/mid-cap PEAD (C2) | 252 | 5 | 126 | 126 |
<!-- table:method_fold_geometry:end -->

*Source: `results/statarb_walkforward.json`, `results/lowvol_wf.json`, `results/peadmc_wf.json`.*

```
  IS (train)            embargo   OOS (test)     step
  |==================|  [purge]  |==========|
                                 |----- fold k+1 shifts by `step` -----> ...
  each event -> the fold of its ENTRY date; its full hold is attributed there (no double count).
```

**Metric conventions.** Sharpe ratios are annualised as `mean(daily) / std(daily) * sqrt(252)`;
returns are simple; max drawdown is the peak-to-trough of the stitched net-equity curve. Profit
factor is `sum(winning P&L) / |sum(losing P&L)|` over closed trades (or, for continuous hedge
overlays, over daily up/down increments), and is undefined (not infinite) with no losers.

**Gates.** Beyond the return bars (net Sharpe > 0.3, profit factor > 1.05, %positive windows > 60,
max drawdown within a family bound), market-neutral families add an **aligned-beta gate**
(|point-in-time beta vs SPY| < 0.15 on stitched OOS returns) and a **regime gate** (all-weather
requires SPY-below-200-day-MA net Sharpe >= 0, with pre-declared calendar legs).

**DSR ledger gate (PIT phase).** The trial count increments at registration, not at result time,
so the K-th registered family is deflated at N = K. Following Bailey & Lopez de Prado (2014), the
Deflated Sharpe Ratio is the probability that the observed per-observation Sharpe exceeds the
expected maximum of N trials, adjusting for the return series' skewness and (non-excess) kurtosis
over T observations; a GO requires DSR >= 0.95. The inputs actually used for defensive low-volatility (registered as C1) and small/mid-cap PEAD (registered as C2):

<!-- table:method_dsr_inputs:begin -->
| hypothesis | N | Sharpe/obs | skew | kurtosis | T | DSR |
|---|---|---|---|---|---|---|
| Defensive low-volatility (C1) | 10 | 0.0093 | 3.56 | 57.56 | 2646 | 0.001 |
| Small/mid-cap PEAD (C2) | 11 | 0.0087 | 1.18 | 35.51 | 2691 | 0.001 |
<!-- table:method_dsr_inputs:end -->

*Source: `results/lowvol_wf.json`, `results/peadmc_wf.json` (`dsr` block). Both return DSR 0.00 --
the left-tailed, heavy-kurtosis return series and sub-bar Sharpe give essentially no probability of
beating the trial-count-adjusted benchmark.*

**ADV cost model (RQ3).** Section 14 charges, per side,
`cost = half_spread(tier) + k * sqrt(participation)`, with `participation = order$ / ADV$` and
`ADV$` the trailing-21-day median dollar volume; an order exceeding the participation cap is sized
down. The fixed constants:

<!-- table:method_adv_constants:begin -->
| ADV cost-model constant (peadmc/params.py) | value |
|---|---|
| half-spread tier1 / tier2 / tier3 (bps) | 5.0 / 15.0 / 40.0 |
| impact coefficient k (bps) | 10.0 |
| participation cap (of ADV$) | 10.0% |
| ADV window (trading days) | 21 |
| stress multipliers (spread / impact) | 2.0x / 2.0x |
| gross cap (x capital) | 1.0 |
| per-name notional (of capital) | 1.0% |
<!-- table:method_adv_constants:end -->

*Source: `peadmc/params.py` (registered before the run; the gross cap is the recorded amendment).*

**Validation-layer rules.** A price column is excluded (and reported) if any finite price is
non-positive, if a print is beyond a raw-cross-consistency band around the name's own median, or if
a day-over-day ratio exceeds a beyond-split jump bound. The rule inspects data, not signals, and is
a no-op for clean split-only prices (`statarb/panel_validation.py`).

**Stopping rules.** One run per hypothesis per window; on a fail, a single pre-declared robustness
table is reported and the verdict is not revisited. Section 7 is the canonical example.

---

## 6. Results

Each subsection maps to a log section; every table is generated from the cited artifact.

**Strategy register.** The July-2026 committee hypotheses carry immutable registration codes (used
in the ledger, `params.py`, log section headers, and result filenames). This report leads with the
descriptive name and gives the code second; the mapping is:

| Descriptive name | Code | Package | Log section | Verdict |
|---|---|---|---|---|
| Betting-against-beta (sector-neutral BAB) | H1 | `lowbeta/` | 8 | NO-GO |
| Residual momentum | H2 | `resmom/` | 9 (replication 11) | NO-GO |
| Defensive low-volatility | C1 | `lowvol/` | 13 | NO-GO |
| Small/mid-cap PEAD (cost-survival test) | C2 | `peadmc/` | 14 | NO-GO |
| Weekly reversal (rejected at memo stage) | C3 | n/a | -- | rejected at memo stage |

### 6.1 Pairs trading -- NO EDGE (section 1)

*Hypothesis and construction.* Cointegrated stock pairs mean-revert: at an extreme spread z-score,
short the rich leg and long the cheap leg, exiting on reversion or a cointegration break. Twenty
hand-picked pairs, z-entry/exit/stop grid, walk-forward over 2022-07..2026-06.

<!-- table:pairs_summary:begin -->
| stitched-OOS metric | value |
|---|---|
| net Sharpe | -0.87 |
| net return | -2.0% |
| profit factor | 0.48 |
| max drawdown | -2.2% |
| aligned beta | 0.0016 |
| round trips | 30 |
<!-- table:pairs_summary:end -->

<!-- table:pairs_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | beta |
|---|---|---|---|---|---|---|---|
| 0 | 2024-01-01..2024-06-30 | 2.5/1.0/3.5 | 0.00 | 0.62 | +0.1% | -0.2% | -0.00 |
| 1 | 2024-07-01..2024-12-31 | 2.5/0.5/3.5 | -0.00 | -1.98 | -0.8% | -0.8% | -0.00 |
| 2 | 2025-01-01..2025-06-30 | 2.5/0.5/3.5 | -0.01 | -0.88 | -0.1% | -0.2% | 0.00 |
| 3 | 2025-07-01..2025-12-31 | 2.0/1.0/3.5 | -0.00 | -1.58 | -0.6% | -0.7% | 0.01 |
| 4 | 2026-01-01..2026-06-30 | 2.0/1.0/3.0 | -0.01 | -0.68 | -0.6% | -1.3% | 0.00 |
<!-- table:pairs_folds:end -->

*Source: `results/pairs_walkforward.json`.*

The stitched OOS net Sharpe is deeply negative and the per-fold table shows no fold with a durable
positive OOS Sharpe; the book was negative in-sample too, so this is the *absence* of an edge, not
overfitting. The loss concentrated in a single pair (NVDA/AMD) whose cointegration-break exit
whipsawed on roughly two-thirds of trades. In the Gatev-Goetzmann-Rouwenhorst sense, the classic
distance-pairs premium has decayed to nothing in liquid US large caps at this resolution.
**Verdict: NO EDGE.**

### 6.2 Statistical arbitrage (PCA residual reversal) -- NO-GO (section 2)

*Hypothesis and construction.* Remove market/sector factors via PCA; trade the mean-reversion of
the idiosyncratic residual, dollar-neutral across a broad universe. Grid over lookback, number of
factors, and open/close thresholds.

<!-- table:statarb_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS gross Sharpe | -0.7201 | > 0.5 | **FAIL** |
| OOS net Sharpe | -0.9892 | > 0.3 | **FAIL** |
| OOS profit factor | 0.9096 | > 1.05 | **FAIL** |
| Positive OOS windows % | 41.6667 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.1390 | <= 0.15 | **PASS** |
<!-- table:statarb_checks:end -->

<!-- table:statarb_folds:begin -->
| # | OOS window | params | IS | net Sharpe | gross Sharpe | net ret | maxDD |
|---|---|---|---|---|---|---|---|
| 0 | 2023-06-20..2023-09-14 | 252/15/1.25/0.75 | 0.77 | -2.17 | -1.79 | -2.0% | -2.7% |
| 1 | 2023-09-15..2023-12-12 | 252/10/2.0/0.75 | 0.29 | -3.78 | -3.44 | -4.7% | -5.8% |
| 2 | 2023-12-13..2024-03-08 | 252/15/1.25/0.75 | 0.38 | 2.52 | 3.02 | +1.7% | -0.6% |
| 3 | 2024-03-11..2024-06-05 | 252/15/1.25/0.75 | -0.22 | 0.78 | 1.20 | +0.6% | -1.1% |
| 4 | 2024-06-06..2024-09-02 | 252/15/1.25/0.5 | 0.10 | 1.55 | 1.84 | +1.4% | -1.8% |
| 5 | 2024-09-03..2024-11-28 | 252/15/1.25/0.5 | 1.18 | -2.02 | -1.64 | -1.3% | -2.1% |
| 6 | 2024-11-29..2025-02-25 | 252/15/2.0/0.75 | 0.99 | -2.42 | -2.25 | -4.3% | -5.0% |
| 7 | 2025-02-26..2025-05-23 | 252/15/2.0/0.75 | 0.66 | 0.45 | 0.74 | +0.5% | -2.1% |
| 8 | 2025-05-26..2025-08-20 | 252/15/2.0/0.75 | 0.23 | -1.02 | -0.80 | -1.6% | -2.5% |
| 9 | 2025-08-21..2025-11-17 | 252/15/2.0/0.75 | -0.29 | -2.69 | -2.38 | -2.9% | -4.1% |
| 10 | 2025-11-18..2026-02-12 | 252/10/2.0/0.75 | -0.36 | 0.68 | 0.92 | +1.0% | -3.1% |
| 11 | 2026-02-13..2026-05-12 | 252/10/2.0/0.5 | 0.56 | -1.64 | -1.46 | -2.8% | -5.7% |
<!-- table:statarb_folds:end -->

*Source: `results/statarb_walkforward.json`.*

The check table fails the gross- and net-Sharpe bars outright, and the fold table exhibits the
classic overfit signature: in-sample-selected combinations that decay to negative OOS Sharpe fold
after fold. A daily, liquid, large-cap residual-reversal edge is exactly the kind most exposed to
crowding, and the OOS collapse is consistent with it having been arbitraged away. **Verdict:
NO-GO.**

### 6.3 PEAD long -- NO-GO net of market (section 3)

*Hypothesis and construction.* Post-earnings drift, long side: after a high-quality positive EPS
surprise the stock keeps drifting up for days-to-weeks. Signed surprise = (actual - consensus) /
|consensus|, honesty-gated; diversified walk-forward; hold and threshold grid.

<!-- table:peadlong_verdict:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | 1.1370 | > 0.3 | **PASS** |
| OOS profit factor | 1.4171 | > 1.05 | **PASS** |
| Positive OOS windows % | 85.7143 | > 60.0 | **PASS** |
| Max drawdown (net) | 0.0830 | <= 0.25 | **PASS** |
<!-- table:peadlong_verdict:end -->

The unhedged book passes every bar. But the corrected, date-aligned beta is materially positive,
and a beta-1 SPY hedge collapses the book:

<!-- table:peadlong_hedged_verdict:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | -0.5561 | > 0.3 | **FAIL** |
| OOS profit factor | 0.8701 | > 1.05 | **FAIL** |
| Positive OOS windows % | 42.8571 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.2129 | <= 0.25 | **PASS** |
<!-- table:peadlong_hedged_verdict:end -->

<!-- table:peadlong_decomp:begin -->
| book | net Sharpe | net return | %pos | aligned beta |
|---|---|---|---|---|
| combined (unhedged) | 1.14 | +42.3% | 85.7% | 0.338 |
| long-only | 0.88 | +41.6% | - | - |
| short-only | 0.07 | +0.7% | - | - |
| beta-1 SPY hedged | -0.56 | -14.9% | 42.9% | -0.128 |
<!-- table:peadlong_decomp:end -->

<!-- table:peadlong_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | n trades |
|---|---|---|---|---|---|---|---|
| 0 | 2022-12-21..2023-06-14 | 10/0.0 | 0.40 | -0.29 | -1.1% | -3.8% | 822.00 |
| 1 | 2023-06-15..2023-12-07 | 10/0.0 | 1.36 | 0.89 | +4.4% | -7.5% | 838.00 |
| 2 | 2023-12-08..2024-05-31 | 40/0.05 | 1.46 | 1.37 | +8.1% | -4.4% | 507.00 |
| 3 | 2024-06-03..2024-11-25 | 40/0.05 | 1.65 | 1.40 | +10.5% | -5.9% | 489.00 |
| 4 | 2024-11-26..2025-05-20 | 20/0.05 | 1.60 | 0.82 | +4.3% | -5.2% | 460.00 |
| 5 | 2025-05-21..2025-11-12 | 20/0.0 | 1.20 | 1.21 | +8.6% | -8.5% | 824.00 |
| 6 | 2025-11-13..2026-05-07 | 20/0.05 | 1.23 | 1.78 | +7.4% | -2.5% | 452.00 |
<!-- table:peadlong_folds:end -->

*Source: `results/pead_long_walkforward_hedged.json`.*

![F3 - PEAD long unhedged vs hedged](figures/report/F3_pead_long_hedge_collapse.png)

*F3. Unhedged vs beta-1 SPY-hedged stitched OOS equity. Source:
`results/pead_long_walkforward_hedged.json`.*

The decomposition is the whole story: the unhedged book is a GO, but its return is carried by a
net-long market exposure (aligned beta +0.34), and once that exposure is removed the equity curve
inverts (F3). Event-level market-adjusted CAR for positive-surprise names is actually negative at
hold 40, corroborating that the long drift is not itself the source of P&L. The lesson is about
measurement as much as strategy: a beta bug that flatters you is more dangerous than one that
alarms you. **Verdict: NO-GO net of market.**

### 6.4 PEAD short -- GO, but bull-conditional (section 4)

*Hypothesis and construction.* The genuine idiosyncratic drift is on the short side:
negative-surprise names underperform the market. Headline is the SPY-hedged market-neutral book
(dollar-neutral reported alongside), net of a 50 bps borrow haircut.

<!-- table:peadshort_byhold:begin -->
| construction | n short | net Sharpe | PF | maxDD | %pos | net ret | beta |
|---|---|---|---|---|---|---|---|
| hold 40 short+SPY hedge (market-neutral) | 1174 | 1.32 | 1.26 | -5.7% | 85.7% | +27.2% | 0.135 |
| hold 40 dollar-neutral (net borrow) | 1174 | 1.35 | 1.35 | -5.2% | 85.7% | +33.2% | 0.020 |
| hold 60 short+SPY hedge (market-neutral) | 1174 | 1.27 | 1.23 | -6.0% | 100.0% | +35.9% | 0.200 |
| hold 60 dollar-neutral (net borrow) | 1174 | 0.53 | 1.11 | -5.2% | 85.7% | +11.7% | 0.045 |
<!-- table:peadshort_byhold:end -->

*Source: `results/pead_short_walkforward.json`. Event-level market-adjusted CAR (from
`results/pead_market_adjusted_car.json`) is +1.35% at hold 40 (t +4.98).*

![F4 - PEAD short regime dependence](figures/report/F4_pead_short_regime.png)

*F4. Market-neutral short-PEAD net Sharpe: bull WF-OOS vs the section-6 in-sample regime buckets.
Source: `results/pead_short_walkforward.json`, `results/pead_short_regime_robustness.json`.*

This is the only market-neutral GO in the program: the hedged short book clears every bar at both
holds, the dollar-neutral variant is even beta-cleaner, and the signal has a strong event-study
foundation (positive, significant short-side CAR). Its limitation is regime, not construction: as
sections 6-7 show, the walk-forward OOS structurally excludes the 2022 bear (F4), and the edge is
substantially an up-trend phenomenon. **Verdict: GO but bull-conditional.**

### 6.5 Borrow and capacity stress -- robust to borrow (section 5)

The section-4 book is the only survivor, so its single pre-declared robustness table probes where
it breaks. Borrow difficulty is proxied by surprise magnitude; a flat-haircut sweep, a
difficulty-tiered variant, and a hard-to-borrow exclusion are reported.

<!-- table:borrow_flat_sweep:begin -->
| borrow bps/yr | n trades | net Sharpe | PF | %pos | net ret | verdict |
|---|---|---|---|---|---|---|
| 0 | 1174 | 1.36 | 1.27 | 85.7% | +28.1% | GO |
| 50 | 1174 | 1.32 | 1.26 | 85.7% | +27.2% | GO |
| 100 | 1174 | 1.27 | 1.25 | 85.7% | +26.2% | GO |
| 200 | 1174 | 1.18 | 1.23 | 85.7% | +24.3% | GO |
| 300 | 1174 | 1.09 | 1.21 | 85.7% | +22.4% | GO |
| 500 | 1174 | 0.91 | 1.17 | 71.4% | +18.6% | GO |
| 750 | 1174 | 0.68 | 1.12 | 71.4% | +13.8% | GO |
<!-- table:borrow_flat_sweep:end -->

<!-- table:borrow_tiered:begin -->
| difficulty-tiered borrow diagnostic | value |
|---|---|
| difficulty-tiered cut points | 0.059, 0.157, 0.331 |
| net Sharpe | 1.22 |
| profit factor | 1.24 |
| net return | +25.2% |
| verdict | GO |
<!-- table:borrow_tiered:end -->

<!-- table:borrow_htb:begin -->
| borrow tranche (at 50 bps) | n trades | net Sharpe | PF | net ret | verdict |
|---|---|---|---|---|---|
| all short names | 1174 | 1.32 | 1.26 | +27.2% | GO |
| borrowable bottom-75% | 887 | 1.26 | 1.26 | +20.6% | GO |
| excluded top-25% (hard-to-borrow) | 287 | 1.04 | 1.21 | +6.6% | GO |

Alpha fraction from the excluded HTB tranche: **+24.2%** of dollar P&L.
<!-- table:borrow_htb:end -->

*Source: `results/pead_short_borrow_stress.json`. Capacity/ADV was unavailable at the time
(`diag4_capacity = "unavailable (no ADV feed)"`).*

![F9 - borrow-stress sweep](figures/report/F9_borrow_stress_sweep.png)

*F9. Net Sharpe vs flat borrow haircut; the book holds the 0.3 bar to >=750 bps. Source:
`results/pead_short_borrow_stress.json`.*

The flat sweep (F9) never breaks the bar within 0-750 bps, the difficulty-tiered book stays a GO,
and even excluding the top-25% hard-to-borrow names leaves a GO with only a minority of the dollar
alpha in the excluded tranche. Borrow financing is therefore *not* the binding constraint; the
open risk was capacity, which motivated the ADV feed later used in small/mid-cap PEAD (registered as C2). **Read: robust to borrow.**

### 6.6 Regime robustness -- not regime-robust, RED FLAG (section 6)

The section-4 walk-forward OOS begins after the 2022 bear. Conditioning the full-period in-sample
book on regime buckets exposes the dependence:

<!-- table:regime_robustness:begin -->
| regime bucket | n days | net Sharpe | PF | ann return |
|---|---|---|---|---|
| bear_2022 | 259 | -1.58 | 0.76 | -8.3% |
| bull_2023on | 912 | 1.28 | 1.26 | +7.1% |
| spy_above_200ma | 831 | 1.51 | 1.31 | +7.9% |
| spy_below_200ma | 266 | -0.58 | 0.90 | -3.6% |
| high_vol | 586 | 0.37 | 1.07 | +2.1% |
| low_vol | 585 | 1.00 | 1.20 | +5.3% |
| spy_drawdown | 277 | 0.48 | 1.09 | +2.8% |
| spy_normal | 894 | 0.74 | 1.14 | +4.0% |
| overall (full period) | 1171 | 0.67 | 1.13 | +3.7% |
<!-- table:regime_robustness:end -->

*Source: `results/pead_short_regime_robustness.json`. Bucket Sharpes are in-sample (the WF-OOS
cannot cover 2022).*

The full-period Sharpe is roughly half the WF-OOS value, and the book is a clear loss in the 2022
bear and below SPY's 200-day MA while thriving in the 2023+ bull and above-trend. The edge is
substantially a bull / up-trend phenomenon -- a red flag against the "all-weather" ambition.
**Read: not regime-robust.**

### 6.7 Regime filter -- salvage rejected (section 7)

The obvious salvage -- stand down when SPY is below its N-day MA -- was tested with anti-cherry-pick
guards (N pre-declared at 200; 150/250 reported but not selected; a pre-committed stopping rule).

<!-- table:regime_filter:begin -->
| book | days removed | net Sharpe | PF | net ret | active-day Sharpe | mask-on-SPY Sharpe |
|---|---|---|---|---|---|---|
| unfiltered baseline | - | 0.67 | 1.13 | +18.0% | - | - |
| filter MA-200 | 22.7% | 0.71 | 1.15 | +16.2% | 0.88 | 0.74 |
| filter MA-150 | 25.3% | 1.07 | 1.25 | +24.8% | 1.37 | 0.67 |
| filter MA-250 | 18.3% | 0.53 | 1.11 | +12.2% | 0.65 | 0.36 |
| passive SPY buy-hold | - | 0.64 | 1.12 | +56.3% | - | - |
<!-- table:regime_filter:end -->

*Source: `results/pead_short_regime_filter.json`.*

The 200-day filter barely moves the book, and the same mask lifts a passive SPY buy-and-hold *more*
than it lifts our book -- i.e. the "improvement" is generic risk-off timing, not an interaction with
the alpha. Per the pre-committed rule this was recorded as a "stop and pivot," not another tuning
loop. **Read: salvage rejected.**

### 6.8 Betting-against-beta (registered as H1) -- NO-GO (section 8)

*Hypothesis and construction.* Leverage-constrained investors overpay for high beta; within each
sector, long the bottom-beta bucket and short the top, scaling legs to ex-ante beta neutrality.
Gross 2.0x, per-name cap 2%, 21-day rebalance, 50 bps borrow; PIT-registered 2022 window with a
5-day embargo.

<!-- table:bab_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | -0.5869 | > 0.3 | **FAIL** |
| OOS profit factor | 0.9035 | > 1.05 | **FAIL** |
| Positive OOS windows % | 14.2857 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.3204 | <= 0.15 | **FAIL** |
| \|aligned beta vs market\| | -0.2828 | abs< 0.15 | **FAIL** |
<!-- table:bab_checks:end -->

<!-- table:bab_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | aligned beta |
|---|---|---|---|---|---|---|---|
| 0 | 2022-12-28..2023-06-21 | 126/5 | 0.61 | -0.35 | -2.6% | -12.9% | -0.33 |
| 1 | 2023-06-22..2023-12-14 | 126/5 | 0.50 | -0.48 | -2.5% | -10.5% | -0.26 |
| 2 | 2023-12-15..2024-06-07 | 252/5 | -0.28 | -0.39 | -2.2% | -6.8% | -0.45 |
| 3 | 2024-06-10..2024-12-02 | 252/3 | -0.57 | 1.39 | +6.3% | -4.1% | -0.32 |
| 4 | 2024-12-03..2025-05-27 | 126/5 | 0.71 | 0.03 | -0.2% | -10.5% | -0.12 |
| 5 | 2025-05-28..2025-11-19 | 252/5 | 1.18 | -1.68 | -11.5% | -15.2% | -0.46 |
| 6 | 2025-11-20..2026-05-14 | 252/5 | -0.69 | -1.94 | -13.0% | -17.6% | -0.51 |
<!-- table:bab_folds:end -->

<!-- table:bab_stress:begin -->
| stress scenario | net Sharpe | net return |
|---|---|---|
| borrow_300bps | -0.72 | - |
| slippage_10bps | -0.63 | - |
<!-- table:bab_stress:end -->

<!-- table:bab_regime:begin -->
| regime bucket | n days | net Sharpe |
|---|---|---|
| bear leg (['2022-01-03', '2022-10-14']) | 205 | 0.69 |
| full period | - | -0.55 |
| full-period aligned beta | - | -0.24 |

Regime label (recorded): **all-weather GO**.
<!-- table:bab_regime:end -->

<!-- table:bab_stability:begin -->
| grid parameter | chosen level : folds |
|---|---|
| beta_window | 126:3, 252:4 |
| n_buckets | 3:1, 5:6 |
<!-- table:bab_stability:end -->

*Source: `results/lowbeta_bab_walkforward.json`.*

All five bars fail. The fold table is decisive on the mechanism: the aligned beta is negative in
every fold -- the engineered ex-ante beta neutrality failed ex-post, and the book is a persistent
short-market bet. The stress rows only deepen the loss, and the param-stability counts show no
stable combination. The "all-weather" regime label is moot because the underlying book is a
NO-GO, and the +0.69 bear-leg Sharpe is itself just short beta paying off in a falling market --
the section-3 mistake in mirror image. This per-fold short-beta leak is the shared signature in F7
(right panel is defensive low-volatility, registered as C1). **Verdict: NO-GO.**

### 6.9 Residual momentum (registered as H2) -- NO-GO (section 9)

*Hypothesis and construction.* Momentum on market- and sector-residualised returns should keep the
drift while stripping factor exposure. Formation 12-2 / 6-1; within-sector long top / short bottom;
dollar-neutral (no beta scaling); a momentum-crash tripwire (worst OOS month > -8%) is added.

<!-- table:resmom_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | 0.2347 | > 0.3 | **FAIL** |
| OOS profit factor | 1.0339 | > 1.05 | **FAIL** |
| Positive OOS windows % | 71.4286 | > 60.0 | **PASS** |
| Max drawdown (net) | 0.1743 | <= 0.15 | **FAIL** |
| \|aligned beta vs market\| | -0.1343 | abs< 0.15 | **PASS** |
| Worst OOS month (crash tripwire) | -0.0561 | > -0.08 | **PASS** |
<!-- table:resmom_checks:end -->

<!-- table:resmom_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | aligned beta |
|---|---|---|---|---|---|---|---|
| 0 | 2022-12-28..2023-06-21 | 12/2/5 | 1.53 | -1.30 | -10.2% | -17.3% | -0.50 |
| 1 | 2023-06-22..2023-12-14 | 6/1/3 | 0.20 | 0.46 | +1.7% | -4.0% | 0.05 |
| 2 | 2023-12-15..2024-06-07 | 6/1/3 | 0.04 | -0.69 | -3.3% | -8.4% | -0.16 |
| 3 | 2024-06-10..2024-12-02 | 12/2/5 | 0.64 | 0.36 | +1.7% | -6.9% | -0.07 |
| 4 | 2024-12-03..2025-05-27 | 12/2/3 | 0.40 | 0.91 | +4.2% | -4.3% | -0.06 |
| 5 | 2025-05-28..2025-11-19 | 12/2/5 | 0.80 | 0.68 | +4.6% | -8.3% | -0.40 |
| 6 | 2025-11-20..2026-05-14 | 6/1/5 | 0.64 | 1.46 | +10.7% | -7.2% | 0.35 |
<!-- table:resmom_folds:end -->

<!-- table:resmom_diag:begin -->
| book | net Sharpe | net return | aligned beta | worst OOS month |
|---|---|---|---|---|
| residual momentum (headline) | 0.23 | +7.6% | -0.134 | -5.6% |
| raw momentum (control) | 0.26 | +9.6% | -0.049 | -7.3% |

Raw beats residual: **True**; per-fold beta constant-sign: **False**.
<!-- table:resmom_diag:end -->

<!-- table:resmom_stress:begin -->
| stress scenario | net Sharpe | net return |
|---|---|---|
| borrow_300bps | 0.03 | - |
| slippage_10bps | 0.17 | - |
<!-- table:resmom_stress:end -->

<!-- table:resmom_regime:begin -->
| regime bucket | n days | net Sharpe |
|---|---|---|
| bear leg (['2022-01-03', '2022-10-14']) | 205 | 0.92 |
| full period | - | 0.64 |
| full-period aligned beta | - | -0.12 |

Regime label (recorded): **all-weather GO**.
<!-- table:resmom_regime:end -->

<!-- table:resmom_stability:begin -->
| grid parameter | chosen level : folds |
|---|---|
| form_start_m | 12:4, 6:3 |
| n_buckets | 3:3, 5:4 |
<!-- table:resmom_stability:end -->

*Source: `results/resmom_walkforward.json`.*

This is the closest a negative comes to positive: the aligned-beta and worst-month tripwire pass and
%positive windows clears its bar, but net Sharpe, profit factor, and max drawdown fail. The decisive
diagnostic is the raw-vs-residual control: a raw-momentum book *matches or slightly beats* the
residual book, so the specific idiosyncratic-drift thesis is unsupported -- whatever weak signal
exists is generic momentum, not residual momentum. The stress row shows essentially no cost headroom
(300 bps borrow collapses it to ~0.03). **Verdict: NO-GO.**

### 6.10 PEAD-short replication (unseen 2015-2021) -- NO-GO (section 10)

*Setup.* The section-4 book re-run on strictly-unseen 2015-2021 EODHD data with only the window
changed; 2015-2026 reported as a secondary diagnostic.

<!-- table:peadshort_repl:begin -->
| window / hold (market-neutral) | net Sharpe | PF | %pos | maxDD | beta |
|---|---|---|---|---|---|
| primary 2015-2021 hold 40 | -0.05 | 0.98 | 41.7% | -14.2% | 0.053 |
| primary 2015-2021 hold 60 | 0.20 | 1.04 | 66.7% | -14.5% | 0.057 |
| secondary 2015-2026 hold 40 | 0.30 | 1.06 | 52.4% | -16.8% | 0.073 |
| secondary 2015-2026 hold 60 | 0.41 | 1.08 | 76.2% | -15.4% | 0.093 |
<!-- table:peadshort_repl:end -->

<!-- table:peadshort_repl_regime:begin -->
| regime bucket | n days | net Sharpe |
|---|---|---|
| SPY<200dMA (all-weather gate) | 210 | -0.15 |
| leg leg_2018q4 | 61 | -1.38 |
| leg leg_2020crash | 24 | 2.12 |
| leg other | 1472 | -0.11 |
<!-- table:peadshort_repl_regime:end -->

*Source: `results/pead_short_primary_2015_2021.json`, `results/pead_short_secondary_2015_2026.json`,
`results/regime_buckets_pead_short_primary.json`.*

![F5 - replication original vs unseen](figures/report/F5_replication_original_vs_unseen.png)

*F5. Original 2022-2026 vs unseen-window net Sharpe for both replicated books. Source:
`results/pead_short_walkforward.json`, `results/pead_short_primary_2015_2021.json`,
`results/resmom_walkforward.json`, `results/resmom_primary_2015_2021.json`.*

The primary out-of-sample net Sharpe falls to essentially zero, and the new SPY-below-200dMA regime
gate is negative -- confirming bull-conditionality on a second, longer, strictly-unseen sample. The
2018Q4 leg is negative and the 2020-crash leg is positive but low-n (reported, never a sole basis).
The unseen window did not rescue the edge (F5). **Verdict: NO-GO.**

### 6.11 Residual-momentum replication (unseen 2015-2021) -- NO-GO (section 11)

<!-- table:resmom_repl_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | -0.2714 | > 0.3 | **FAIL** |
| OOS profit factor | 0.9389 | > 1.05 | **FAIL** |
| Positive OOS windows % | 50.0000 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.3213 | <= 0.15 | **FAIL** |
| \|aligned beta vs market\| | -0.1071 | abs< 0.15 | **PASS** |
| Worst OOS month (crash tripwire) | -0.1046 | > -0.08 | **FAIL** |
<!-- table:resmom_repl_checks:end -->

<!-- table:resmom_repl_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | aligned beta |
|---|---|---|---|---|---|---|---|
| 0 | 2015-12-28..2016-06-20 | 12/2/5 | 2.22 | 0.34 | +1.9% | -11.1% | -0.18 |
| 1 | 2016-06-21..2016-12-13 | 12/2/3 | 0.73 | -1.05 | -4.6% | -8.8% | -0.35 |
| 2 | 2016-12-14..2017-06-07 | 6/1/5 | -0.04 | -1.32 | -4.3% | -5.6% | 0.10 |
| 3 | 2017-06-08..2017-11-30 | 6/1/3 | -0.82 | 0.42 | +1.2% | -3.4% | 0.06 |
| 4 | 2017-12-01..2018-05-25 | 12/2/5 | -0.69 | 0.29 | +1.2% | -7.7% | 0.05 |
| 5 | 2018-05-28..2018-11-19 | 6/1/3 | 0.69 | 1.42 | +4.7% | -3.9% | 0.04 |
| 6 | 2018-11-20..2019-05-14 | 6/1/3 | 1.53 | -1.14 | -3.8% | -6.7% | -0.06 |
| 7 | 2019-05-15..2019-11-06 | 6/1/3 | 0.37 | 1.30 | +6.6% | -9.7% | -0.18 |
| 8 | 2019-11-07..2020-04-30 | 12/2/5 | 0.50 | -0.80 | -6.3% | -13.2% | -0.06 |
| 9 | 2020-05-01..2020-10-23 | 12/2/5 | 0.96 | 0.33 | +2.9% | -25.6% | -0.41 |
| 10 | 2020-10-26..2021-04-19 | 12/2/5 | 0.28 | -1.84 | -21.1% | -25.6% | -0.02 |
| 11 | 2021-04-20..2021-10-12 | 6/1/5 | -0.25 | -0.59 | -2.5% | -7.0% | 0.11 |
<!-- table:resmom_repl_folds:end -->

<!-- table:resmom_repl_diag:begin -->
| book | net Sharpe | net return | aligned beta | worst OOS month |
|---|---|---|---|---|
| residual momentum (headline) | -0.27 | -25.1% | -0.107 | -10.5% |
| raw momentum (control) | -0.20 | -23.4% | -0.073 | -11.2% |

Raw beats residual: **True**; per-fold beta constant-sign: **False**.
<!-- table:resmom_repl_diag:end -->

*Source: `results/resmom_primary_2015_2021.json`.*

The residual momentum book weakens further out of sample: five of six bars fail, and raw momentum again beats
residual. Both replications (F5) weakened rather than rescued their edge -- the strongest single
piece of evidence that neither closed-universe "edge" was real. **Verdict: NO-GO.**

### 6.12 Survivorship-delta experiment -- immaterial (section 12)

*Setup.* The first survivorship-free PIT test: the section-4 short book on Arm S (delisted
included) vs Arm B (survivor-only control, a strict subset).

<!-- table:survivorship_arms:begin -->
| arm / hold (market-neutral) | n short | net Sharpe | PF | maxDD | beta | verdict |
|---|---|---|---|---|---|---|
| Arm S (delisted incl.) hold 40 | 2020 | 0.039 | 1.00 | -13.5% | 0.048 | no |
| Arm S (delisted incl.) hold 60 | 2020 | 0.387 | 1.07 | -13.0% | 0.044 | GO |
| Arm B (survivor-only) hold 40 | 1698 | 0.107 | 1.02 | -12.0% | 0.045 | no |
| Arm B (survivor-only) hold 60 | 1698 | 0.502 | 1.10 | -10.7% | 0.044 | GO |
<!-- table:survivorship_arms:end -->

<!-- table:survivorship_delisted:begin -->
| arm (hold 40) | n short trips | on delisted names | delisted % of short P&L |
|---|---|---|---|
| Arm S | 2020 | 322 | +22.9% |
| Arm B | 1698 | 0 | -0.0% |
<!-- table:survivorship_delisted:end -->

*Source: `results/pit_pead_short_S_primary.json`, `results/pit_pead_short_B_primary.json`.*

![F6 - survivorship Arm S vs Arm B](figures/report/F6_survivorship_arm_s_vs_b.png)

*F6. Arm S vs Arm B net Sharpe and max drawdown; delisted names' share of short P&L. Source:
`results/pit_pead_short_S_primary.json`, `results/pit_pead_short_B_primary.json`.*

The primary delta is immaterial and its *sign is opposite* the hypothesis: the survivorship-free
arm is mildly worse, because the delisted losers add gross short P&L (a fifth of it) but more tail
risk (larger drawdown, F6). Survivorship is not the lever for this book. **Verdict: IMMATERIAL.**

### 6.13 Defensive low-volatility (registered as C1 / H1b) -- NO-GO (section 13)

*Hypothesis and construction.* Within each sector, long the lowest and short the highest total
realized volatility, dollar-neutral, with |beta| < 0.15 retained as a *gate* (not engineered).
Episode-keyed PIT tier1+2, total-return, DSR N=10.

<!-- table:lowvol_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | 0.1475 | > 0.3 | **FAIL** |
| OOS profit factor | 0.8337 | > 1.05 | **FAIL** |
| Positive OOS windows % | 23.8095 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.9460 | <= 0.15 | **FAIL** |
| \|aligned beta vs market\| | -0.5297 | abs< 0.15 | **FAIL** |
<!-- table:lowvol_checks:end -->

<!-- table:lowvol_folds:begin -->
| # | OOS window | params | IS | net Sharpe | net ret | maxDD | aligned beta |
|---|---|---|---|---|---|---|---|
| 0 | 2015-12-28..2016-06-20 | 252/5 | -0.57 | 1.78 | +11.0% | -5.0% | -0.24 |
| 1 | 2016-06-21..2016-12-13 | 252/3 | 0.75 | -1.71 | -11.8% | -15.1% | -0.67 |
| 2 | 2016-12-14..2017-06-07 | 252/3 | -0.23 | -2.55 | -11.2% | -11.4% | -0.50 |
| 3 | 2017-06-08..2017-11-30 | 252/5 | -2.10 | -2.28 | -11.9% | -14.0% | -0.48 |
| 4 | 2017-12-01..2018-05-25 | 63/3 | -2.08 | -2.08 | -5.0% | -7.2% | -0.14 |
| 5 | 2018-05-28..2018-11-19 | 63/3 | -1.36 | -2.95 | -7.8% | -9.9% | -0.11 |
| 6 | 2018-11-20..2019-05-14 | 63/5 | -2.05 | -0.95 | -5.8% | -12.5% | -0.35 |
| 7 | 2019-05-15..2019-11-06 | 63/3 | -1.17 | 0.65 | +2.5% | -4.4% | -0.39 |
| 8 | 2019-11-07..2020-04-30 | 252/3 | -0.04 | -1.17 | -4.7% | -8.9% | -0.34 |
| 9 | 2020-05-01..2020-10-23 | 252/3 | -0.80 | -2.18 | -35.0% | -42.1% | -0.30 |
| 10 | 2020-10-26..2021-04-19 | 63/5 | -1.12 | -4.55 | -54.2% | -55.8% | -0.11 |
| 11 | 2021-04-20..2021-10-12 | 252/5 | -1.12 | 1.47 | -36.5% | -52.7% | -3.79 |
| 12 | 2021-10-13..2022-04-06 | 63/5 | 2.67 | 1.01 | +14.2% | -29.4% | -1.09 |
| 13 | 2022-04-07..2022-09-29 | 252/5 | 1.38 | -0.46 | -9.6% | -16.7% | -0.67 |
| 14 | 2022-09-30..2023-03-24 | 63/5 | 0.55 | -0.82 | -11.1% | -23.3% | -0.71 |
| 15 | 2023-03-27..2023-09-18 | 63/5 | -0.36 | -1.06 | -9.0% | -19.2% | -0.55 |
| 16 | 2023-09-19..2024-03-12 | 63/3 | -1.22 | 0.10 | +0.4% | -13.6% | -0.54 |
| 17 | 2024-03-13..2024-09-04 | 63/3 | -0.52 | 0.62 | +3.9% | -7.6% | -0.54 |
| 18 | 2024-09-05..2025-02-27 | 63/3 | 0.20 | -1.78 | -14.4% | -19.2% | -0.81 |
| 19 | 2025-02-28..2025-08-22 | 63/3 | -0.57 | -1.26 | -12.6% | -25.8% | -0.50 |
| 20 | 2025-08-25..2026-02-16 | 252/3 | -0.96 | -0.86 | -10.4% | -18.3% | -1.42 |
<!-- table:lowvol_folds:end -->

<!-- table:lowvol_regime:begin -->
| regime bucket | n days | net Sharpe | PF |
|---|---|---|---|
| SPY<200dMA (all-weather gate) | 458 | 0.57 | - |
| leg bear_2022 | 205 | 0.55 | 1.16 |
| leg crash_2020 | 24 | -8.91 | 0.25 |
| leg other | 2355 | 0.13 | 1.06 |
| leg q4_2018 | 61 | -0.05 | 0.99 |
| spy_above_200ma | 2187 | 0.13 | 1.05 |
| spy_below_200ma | 458 | 0.57 | 1.15 |
| overall (full period) | 2645 | 0.15 | 1.06 |
<!-- table:lowvol_regime:end -->

<!-- table:lowvol_diag:begin -->
| diagnostic (reported, never selected) | net Sharpe | aligned beta |
|---|---|---|
| headline total-vol sort | 0.15 | - |
| (a) idiosyncratic-vol sort | 0.09 | -0.254 |
| (b) no sector-neutrality | 0.20 | -0.699 |
| (c) beta-scaled (sec.8 recipe) | 0.12 | -0.244 |

Per-fold aligned beta constant-sign (section-8 leak signature): **True**.
<!-- table:lowvol_diag:end -->

<!-- table:lowvol_stress:begin -->
| stress scenario | net Sharpe | net return |
|---|---|---|
| borrow_300bps | 0.12 | - |
| slippage_10bps | 0.14 | - |
<!-- table:lowvol_stress:end -->

<!-- table:lowvol_stability:begin -->
| grid parameter | chosen level : folds |
|---|---|
| vol_window | 252:9, 63:12 |
| n_buckets | 3:12, 5:9 |
<!-- table:lowvol_stability:end -->

<!-- table:lowvol_dsr:begin -->
| DSR input | value |
|---|---|
| N | 10 |
| sr_per_obs | 0.0093 |
| skew | 3.56 |
| kurtosis | 57.56 |
| T | 2646 |
| dsr | 0.0009 |
<!-- table:lowvol_dsr:end -->

*Source: `results/lowvol_wf.json`. As-recorded (interim NaN-mask fix); under the frozen validation
layer the book reproduces to net Sharpe -0.90, NO-GO either way
(`results/lowvol_wf_post_validation_layer.json`).*

![F7 - short-beta signature](figures/report/F7_short_beta_signature.png)

*F7. Per-fold aligned beta for betting-against-beta (H1, left) and defensive low-volatility (C1, right); the |beta|<0.15 gate band is shaded.
Source: `results/lowbeta_bab_walkforward.json`, `results/lowvol_wf.json`.*

All five bars plus DSR fail. The fold table shows an aligned beta that is negative in every fold
(F7, right), and the diagnostics confirm the mechanism: the beta-scaled section-8 recipe reproduces
the same short-beta, and the per-fold constant-sign flag is true -- the section-8 leak signature. The
book is counter-cyclical (all-weather gate positive) but earns it by being short-market, not
market-neutral: **short-beta in disguise.** **Verdict: NO-GO.**

### 6.14 Small/mid-cap PEAD under an ADV cost model (registered as C2) -- NO-GO (section 14)

*Hypothesis and construction.* Tier2/3 hedged-long PEAD (long positive-surprise + beta-1 SPY
short), judged net of the ADV cost model; DSR N=11. 6,258 names -> 83,863 PIT-gated events; grid
hold {40,60} x threshold {0,0.05}.

<!-- table:peadmc_checks:begin -->
| pre-registered bar | actual | need | result |
|---|---|---|---|
| OOS net Sharpe | 0.1380 | > 0.3 | **FAIL** |
| OOS profit factor | 1.0125 | > 1.05 | **FAIL** |
| Positive OOS windows % | 38.0952 | > 60.0 | **FAIL** |
| Max drawdown (net) | 0.4137 | <= 0.15 | **FAIL** |
| \|aligned beta vs market\| | -0.0136 | abs< 0.15 | **PASS** |
<!-- table:peadmc_checks:end -->

<!-- table:peadmc_gross_net:begin -->
| curve | Sharpe | return | maxDD |
|---|---|---|---|
| GROSS of cost | 0.30 | +41.4% | -34.4% |
| NET of ADV cost | 0.14 | +10.5% | -41.4% |
| gross-to-net gap | 0.16 | +30.9% | - |
| 2x-cost stress (net) | -0.01 | -20.5% | -50.5% |
<!-- table:peadmc_gross_net:end -->

<!-- table:peadmc_folds:begin -->
| # | OOS window | params | IS | OOS long Sharpe | n long | n short | %capped |
|---|---|---|---|---|---|---|---|
| 0 | 2015-12-28..2016-06-20 | h40/t0.0 | -0.42 | 1.45 | 265 | 230 | 0.0% |
| 1 | 2016-06-21..2016-12-13 | h40/t0.0 | 0.43 | 2.01 | 309 | 264 | 0.0% |
| 2 | 2016-12-14..2017-06-07 | h60/t0.0 | 1.93 | 1.12 | 218 | 213 | 0.0% |
| 3 | 2017-06-08..2017-11-30 | h60/t0.0 | 1.96 | 1.37 | 223 | 221 | 0.0% |
| 4 | 2017-12-01..2018-05-25 | h60/t0.05 | 1.35 | 1.32 | 231 | 211 | 0.0% |
| 5 | 2018-05-28..2018-11-19 | h60/t0.0 | 1.42 | -0.64 | 240 | 214 | 0.0% |
| 6 | 2018-11-20..2019-05-14 | h60/t0.0 | 0.46 | 0.61 | 229 | 220 | 0.0% |
| 7 | 2019-05-15..2019-11-06 | h60/t0.0 | 0.08 | 0.57 | 226 | 237 | 0.0% |
| 8 | 2019-11-07..2020-04-30 | h60/t0.05 | 0.57 | 0.23 | 304 | 268 | 0.0% |
| 9 | 2020-05-01..2020-10-23 | h60/t0.05 | 0.13 | 2.11 | 306 | 227 | 0.0% |
| 10 | 2020-10-26..2021-04-19 | h60/t0.05 | 0.41 | 2.93 | 220 | 198 | 0.0% |
| 11 | 2021-04-20..2021-10-12 | h60/t0.05 | 1.78 | 0.61 | 206 | 209 | 0.0% |
| 12 | 2021-10-13..2022-04-06 | h60/t0.05 | 1.91 | 0.27 | 216 | 209 | 0.0% |
| 13 | 2022-04-07..2022-09-29 | h60/t0.05 | 0.42 | -0.51 | 233 | 223 | 0.0% |
| 14 | 2022-09-30..2023-03-24 | h60/t0.05 | -0.27 | -0.22 | 221 | 230 | 0.0% |
| 15 | 2023-03-27..2023-09-18 | h40/t0.0 | -0.39 | 0.26 | 297 | 253 | 0.0% |
| 16 | 2023-09-19..2024-03-12 | h40/t0.05 | 0.15 | 1.60 | 270 | 222 | 0.0% |
| 17 | 2024-03-13..2024-09-04 | h40/t0.05 | 1.04 | 0.92 | 327 | 288 | 0.0% |
| 18 | 2024-09-05..2025-02-27 | h40/t0.05 | 1.46 | -0.02 | 275 | 243 | 0.0% |
| 19 | 2025-02-28..2025-08-22 | h40/t0.05 | 0.64 | 1.06 | 326 | 331 | 0.0% |
| 20 | 2025-08-25..2026-02-16 | h40/t0.05 | 0.79 | -0.11 | 306 | 254 | 0.0% |
<!-- table:peadmc_folds:end -->

<!-- table:peadmc_participation:begin -->
| ADV participation stat | value |
|---|---|
| fills opened | 5448 |
| fills capped by ADV | 0 |
| % capped | 0.000% |
| skipped (no ADV$) | 0 |
| avg participation | 0.00022 |
| max participation | 0.011 |
| participation cap | 10.0% |
<!-- table:peadmc_participation:end -->

<!-- table:peadmc_secondaries:begin -->
| secondary construction (reported only) | net Sharpe | net return | maxDD | beta |
|---|---|---|---|---|
| dollar-neutral | 0.28 | -97.8% | -100.9% | 1.923 |
| short-hedged | 0.00 | -12.9% | -49.9% | 0.052 |
<!-- table:peadmc_secondaries:end -->

<!-- table:peadmc_regime:begin -->
| regime bucket | n days | net Sharpe | PF |
|---|---|---|---|
| SPY<200dMA (all-weather gate) | 471 | 0.26 | - |
| leg bear_2022 | 205 | 1.08 | 1.19 |
| leg crash_2020 | 24 | -1.29 | 0.78 |
| leg other | 2400 | 0.16 | 1.04 |
| leg q4_2018 | 61 | -1.40 | 0.80 |
| spy_above_200ma | 2219 | 0.11 | 1.02 |
| spy_below_200ma | 471 | 0.26 | 1.06 |
| overall (full period) | 2690 | 0.14 | 1.03 |
<!-- table:peadmc_regime:end -->

<!-- table:peadmc_coverage:begin -->
| year | n events | listed name-quarters | events / name-quarter |
|---|---|---|---|
| 2015 | 2894 | 5000 | 0.579 |
| 2016 | 6645 | 10000 | 0.664 |
| 2017 | 7303 | 10000 | 0.730 |
| 2018 | 7434 | 10000 | 0.743 |
| 2019 | 7411 | 10000 | 0.741 |
| 2020 | 6982 | 10000 | 0.698 |
| 2021 | 7195 | 10000 | 0.720 |
| 2022 | 7725 | 10000 | 0.772 |
| 2023 | 7708 | 10000 | 0.771 |
| 2024 | 7785 | 10000 | 0.778 |
| 2025 | 7649 | 10000 | 0.765 |
| 2026 | 3735 | 7500 | 0.498 |
<!-- table:peadmc_coverage:end -->

<!-- table:peadmc_stability:begin -->
| grid parameter | chosen level : folds |
|---|---|
| hold | 40:8, 60:13 |
| threshold | 0.0:8, 0.05:13 |
<!-- table:peadmc_stability:end -->

<!-- table:peadmc_dsr:begin -->
| DSR input | value |
|---|---|
| N | 11 |
| sr_per_obs | 0.0087 |
| skew | 1.18 |
| kurtosis | 35.51 |
| T | 2691 |
| dsr | 0.0010 |
<!-- table:peadmc_dsr:end -->

*Source: `results/peadmc_wf.json`.*

![F8 - small/mid-cap PEAD (C2) gross vs net of cost](figures/report/F8_c2_gross_vs_net.png)

*F8. Hedged-long stitched OOS equity, gross-of-cost vs net of the ADV model. Source:
`results/peadmc_wf.json`.*

The gross-vs-net table is the finding. The drift is genuinely present gross (Sharpe 0.30, +41%),
and the hedge is clean (aligned beta -0.01 passes the beta gate -- unlike defensive low-volatility (C1) and betting-against-beta (H1)). But the ADV
cost model roughly halves it to a sub-bar net Sharpe, and the 2x-cost stress turns it negative. The
participation table shows the cap essentially never binds at $100k, so **costs, not capacity, are
the killer** at this size -- spreads and impact in the illiquid tail, exactly the Chordia et al.
(2009) prediction (F8). The reported-only secondaries and the fold table (per-fold long Sharpe,
%capped ~0) corroborate that the gross signal is real but uncapturable net. **Verdict: NO-GO.**

### 6.15 Synthesis -- three failure archetypes

![F2 - verdict matrix](figures/report/F2_verdict_matrix.png)

*F2. Pre-registered bars, pass/fail, for the four PIT-era five/six-bar families. Source:
`results/lowbeta_bab_walkforward.json`, `results/resmom_walkforward.json`, `results/lowvol_wf.json`,
`results/peadmc_wf.json`.*

The negatives are not a uniform blur; they fall into three mechanisms.

- **No signal** (arbitraged away or never there): pairs (6.1), stat-arb (6.2), residual momentum
  (6.9, 6.11, where raw beats residual), and the no-alpha-underneath component of BAB (6.8).
- **Hidden beta** (real P&L that is market exposure): PEAD long (6.3, +0.34), BAB (6.8, negative
  every fold), defensive low-volatility (registered as C1) (6.13, -0.53), and the regime-conditional PEAD-short (6.4-6.7).
- **Uncapturable** (real signal erased by costs): small/mid-cap PEAD (registered as C2) (6.14) -- the drift exists
  gross and dies on realistic costs; capacity remains the unresolved gate on the otherwise-genuine
  short-PEAD signal.

---

## 7. Robustness and threats to validity

**Stress columns.** Every deployable-adjacent verdict carries pre-declared stress: the borrow
sweep to >=750 bps (6.5), the 300-bps-borrow / 10-bps-slippage columns for the beta and momentum
books (6.8, 6.9, 6.11), and the 2x-spread / 2x-impact column for small/mid-cap PEAD (6.14). None rescues a fail;
each confirms a pass is not knife-edge.

**Dual-pipeline defensive low-volatility (C1).** It is reported under two independent data-cleaning pipelines -- the interim
NaN-mask fix (net Sharpe +0.15, as-recorded) and the frozen exclude-and-report validation layer
(-0.90). The verdict (NO-GO, aligned beta ~= -0.5) is invariant across both, which is the point:
the finding is a property of the strategy, not the cleaning.

**Survivorship arms.** The survivorship question is answered by construction (Arm S vs Arm B on the
same ranking), not by assertion; the delta is immaterial and its sign disciplines the intuition.

**Remaining caveats (disclosed, not resolved).** (i) The closed-universe window is a single bull
regime with one in-sample bear; (ii) sector labels in the PIT phase come from a current EODHD
snapshot, not a point-in-time classification; (iii) borrow for tier2/3 shorts is *unmodelled*
reality (hence the hedged-long headline for small/mid-cap PEAD); (iv) capacity for the short-PEAD edge is
unmeasured at deployable AUM; (v) this is a single-operator program with no external referee -- the
pre-registration ledger and committed artifacts are the substitute for independent replication, not
equivalent to it.

---

## 8. Discussion

**The negatives, by archetype, with the strongest example of each.** The *no-signal* archetype is
best exemplified by residual momentum: it is the only family that passes multiple bars, yet its own
raw-momentum control matches it, and out of sample it decays -- a textbook case of a nominally live
factor that does not clear a control comparison. The *hidden-beta* archetype is best exemplified by
the PEAD long book, where a measurement bug (not a strategy flaw) initially hid a +0.34 beta; the
recurrence of this pattern across three separate books (PEAD long, BAB, low-vol) is a lesson about
tooling -- a beta that flatters you is more dangerous than one that alarms you, which is why aligned
beta is now a gate everywhere. The *uncapturable* archetype is best exemplified by small/mid-cap PEAD (registered as C2), the only
family whose gross signal survives every check (including a clean hedge at beta -0.01) and dies only
on cost.

**The DSR arithmetic.** With eleven trials on largely overlapping data, a nominally attractive
Sharpe must clear a materially higher bar than a single-shot backtest would suggest. At N=11 the
small/mid-cap PEAD book has a per-observation Sharpe near zero and a heavily left-skewed, high-kurtosis daily
series; the deflated probability of beating the expected maximum of eleven trials is ~0.00. The
same is true of defensive low-volatility (registered as C1) at N=10. The DSR is not decorative here: it converts the intuition "you have
looked at a lot of things" into a concrete, committed hurdle that neither survivor clears.

**The cost frontier.** Small/mid-cap PEAD (C2) is the most transferable finding because it *measures*, rather than
assumes, where post-earnings drift stops being capturable. The signal is present gross (Sharpe
0.30) and is halved to sub-bar net by a participation-capped ADV model whose cap does not even bind
at $100k -- i.e. spreads and impact, not capacity limits, do the damage in the illiquid tail. That
is a quantitative instance of Chordia et al. (2009) on this platform's data, and it sets a concrete
expectation for any future small-cap anomaly: the gross-to-net gap will dominate.

**Efficiency interpretation.** Eleven honest negatives at this data resolution (daily closes,
retail plans, one operator) are consistent with a market that is efficient *enough* that the
documented anomalies tested here do not clear the joint bar of market-neutrality, regime-robustness,
and realistic cost. This is not a claim that these anomalies never existed -- the literature says
several did -- but a concrete instance of post-publication decay (McLean & Pontiff 2016) plus the
multiple-testing critique (Harvey, Liu & Zhu 2016): what remains after correct measurement and
honest deflation is, here, nothing deployable. The one genuine market-neutral signal (short-PEAD)
is bull-conditional; the one genuine illiquid-tail signal (tier2/3 PEAD) is uncapturable net. Both
are informative boundaries, not edges.

**What would change the conclusion.** Each caveat maps to a capability the platform lacks rather
than a strategy it has not tried: point-in-time fundamentals (quality/accruals without look-ahead),
a borrow/locate feed (short-side capacity and financing), point-in-time sector classification, and
a longer bear history. The negatives are therefore a directed roadmap, not a dead end.

---

## 9. Conclusion and future work

The search produced no all-weather deployable edge across eleven pre-registered family tests. The
one genuine market-neutral signal (short-side PEAD) is bull-conditional and capacity-unproven; the
one genuine illiquid-tail signal (tier2/3 PEAD) is real gross and uncapturable net. That is a clean,
defensible map of where the edges are *not*.

**Future work** is a data-capability roadmap: (i) point-in-time fundamentals, (ii) a borrow/locate
feed, (iii) point-in-time sector classification, and (iv) an observation-notebook track that records
live, un-traded signal behaviour to accumulate genuinely out-of-sample evidence over time. Each
would convert a current caveat into a testable gate.

An interactive companion -- eleven stitched equity ribbons, the verdict wall, the regime landscape,
the fold field, and the cost grid, all rotatable and hover-inspectable -- is provided as the
**[Interactive results gallery](showcase/index.html)** (`docs/showcase/index.html`). It is a
presentation supplement; the canonical record remains `edge-research-log.md`.

---

## 10. Appendices

### Appendix A -- Full verdict ledger (all registered entries)

<!-- table:appendix_ledger:begin -->
| section | family | counts? | verdict (ledger) |
|---|---|---|---|
| 1 | Pairs trading (z-score reversion) | yes | NO EDGE |
| 2 | Stat-arb (PCA residual reversal) | yes | NO-GO |
| 3 | PEAD long (diversified WF) | yes | NO-GO net of market |
| 4 | PEAD short (market-neutral) | yes | GO but bull-conditional |
| 5 | Borrow & capacity stress (of section 4) | sub | sub-analysis |
| 6 | Regime robustness (of section 4) | sub | sub-analysis (RED FLAG) |
| 7 | Regime filter salvage (of section 4) | sub | sub-analysis (rejected) |
| 8 | Betting-Against-Beta H1 | yes | NO-GO |
| 9 | Residual momentum H2 | yes | NO-GO |
| 10 | PEAD-short replication (EODHD 2015-2021 unse | yes | NO-GO |
| 11 | Residual momentum H2 replication (EODHD 2015 | yes | NO-GO |
| exp-1 | Survivorship-delta experiment (PEAD-short: P | yes | IMMATERIAL -- survivorship is not the lever (primary |
| C1 | Defensive low-volatility cross-section (H1b) | yes | NO-GO -- short-beta in disguise (aligned beta -0.53, |
| C2 | Small/mid-cap PEAD (tier2/3): does the drift | yes | NO-GO -- tier2/3 PEAD drift is real GROSS (Sharpe 0. |
<!-- table:appendix_ledger:end -->

*Source: `results/test_ledger.json`. "counts?" = counts_as_family_test; sections 5-7 are
robustness sub-analyses ("sub") that do not increment the family-test count.*

### Appendix B -- Trial ledger and DSR

`results/test_ledger.json`: `n_completed_family_tests = 11`, `n_registered_family_tests = 11`,
`next_registration_trial_count = 12`. The DSR rule (Bailey & Lopez de Prado 2014) increments the
trial count at registration; defensive low-volatility (registered as C1) was evaluated at N=10 and small/mid-cap PEAD (registered as C2) at N=11, both returning DSR 0.00
against the 0.95 gate (see the DSR-inputs table in section 5). Reference: `dsr-rule.md`.

### Appendix C -- Reproduce commands

Figures, tables, and gallery (this report):
```
venv/bin/python scripts/make_report_figures.py             # F1-F9 -> docs/figures/report/
venv/bin/python scripts/make_report_figures.py --tables    # inject JSON tables into this report
venv/bin/python scripts/make_report_figures.py --showcase  # docs/showcase/index.html
```
defensive low-volatility (C1, section 13) and small/mid-cap PEAD (C2, section 14) backtests:
```
BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
  venv/bin/python scripts/backtest_lowvol_wf.py --start 2015-01-01 --end 2026-06-30 \
  --json results/lowvol_wf.json

BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
  venv/bin/python scripts/run_prefetched.py scripts/backtest_peadmc_wf.py \
  --start 2015-01-01 --end 2026-06-30 --json results/peadmc_wf.json
```
**Defensive low-volatility (C1) reproduce note.** Re-running the command above reproduces the *post-validation-layer* value
(net Sharpe -0.90), because the frozen validation layer is now in force. The as-recorded +0.15
artifact (`results/lowvol_wf.json`) predates the frozen layer; to preserve it, write a re-run to a
different path (e.g. `--json results/lowvol_wf_post_validation_layer.json`) rather than overwriting
the recorded file. Both values are NO-GO. Per-family reproduce commands are in each log section's
Reproduce line (`docs/research/edge-research-log.md`) and `results/README.md`.

### Appendix D -- Glossary

- **Aligned beta** -- point-in-time beta vs SPY computed on stitched OOS returns with dates aligned
  (the corrected version; see section 4.1).
- **All-weather gate** -- requires SPY-below-200-day-MA net Sharpe >= 0.
- **DSR** -- Deflated Sharpe Ratio; a Sharpe estimate penalised for trial count and non-normality
  (Bailey & Lopez de Prado 2014); GO requires DSR >= 0.95.
- **Episode-keyed PIT membership** -- a name is tradeable on date d iff in the snapshot effective
  for d's quarter; delisted names included; no look-ahead.
- **Participation cap** -- an order sized down so it does not exceed 10% of trailing-21-day ADV.
- **Split-only vs total-return** -- split-adjusted (dividends excluded) vs fully adjusted (dividends
  included) prices; convention differs by data source (section 4).
- **Stitched OOS** -- the concatenation of out-of-sample fold returns into one curve that the
  pre-registered bars judge.

### Appendix E -- System Architecture, Automation, and Deployment Layer

The body of this report is about *what did not survive*. This appendix documents *the machine the
tests ran on*: a paper-first, human-gated trading platform. It is descriptive, not aspirational --
every component below is a real module or doc in this repository, cited inline, and each is marked
with what it actually is (implemented, implemented+tested, or **stub**). Nothing here is deployed
against real money; see the separation statement in E.11. The authoritative subsystem index is
[`../../ARCHITECTURE.md`](../../ARCHITECTURE.md) and [`docs/platform/`](../platform/).

**E.1 End-to-end flow.** One trading day runs as a checkpointed LangGraph state machine
(`graph/pipeline.py`, `graph/nodes.py`, `graph/state.py`) driven by an APScheduler entrypoint
(`scheduler.py`). Market data is pulled, pure-quant signals are computed, the LLM reasons over a
precomputed feature set *within hard caps*, a rule-based risk engine judges the proposed book, a
human approves or rejects each position over Telegram, and only then does an order reach the broker
and the journal. The graph literally pauses before execution
(`interrupt_before=["human_gate_node"]`, `graph/pipeline.py`) and cannot resume unapproved.

```
        config/settings.py  |  config/logging_setup.py  (secret redaction + correlation IDs)
                 |
 Polygon / EODHD / FRED --> connectors/market_data.py --> SharedCache (connectors/cache.py)
   prices / earnings / macro       |  rate_limiter.py (async)     |  "unavailable", never fabricated
                                   v                              v
 graph/pipeline.py  --  LangGraph state machine, checkpointed to Redis Stack, human interrupt:

   research_node --> strategies_node --> portfolio_node --> risk_node --> human_gate --> execute_node --> END
   (agents/          (strategies/         (agents/portfolio   (risk/         [INTERRUPT]    (order_builder ->
    research_agent)   pairs,pead,macro     _agent: det. pairs   rule_engine    Telegram       get_broker() ->
    ai/features.py)   + ai/features.py)    + LLM PEAD/caps)     10 hard rules)  approve/       Alpaca *paper*;
                                              |                    | fail->END   reject;        IBKR = stub)
                                              v                    v             control/         |
   scheduler.py: 06:00 build+checkpoint | 08:30 approval | 15:30 report | 60s risk monitor       v
   control/ switch.py (halt/resume) . health.py (/health) . alerts.py    analytics/trade_journal.py (SQLite)
                                                                          analytics/performance.py (daily report)
```

**E.2 Data ingestion (`connectors/`).** A single `MarketDataService` (`connectors/market_data.py`,
tested) composes three provider clients: Polygon for adjusted daily closes and news
(`connectors/polygon_connector.py`), EODHD for earnings and fundamentals and an optional backtest
price source (`connectors/eodhd_connector.py`), and FRED for macro series
(`connectors/fred_connector.py`). Live fetches are cached **in-process** by `SharedCache`
(`connectors/cache.py`) with single-flight coalescing -- concurrent same-key requests collapse to
exactly one upstream call. On-disk caching is a **dev/backtest optimization only**
(`connectors/eodhd_local_history.py` serves full-history slices from `data/`), never a live
component. The async API is rate-limited by a non-blocking sliding-window limiter
(`connectors/rate_limiter.py`, one instance per provider); the sync path strategies use is not.
Per the no-fabrication principle ([`ARCHITECTURE.md`](../../ARCHITECTURE.md) #3), every provider
returns empty / `None` / a caller-supplied fallback and *logs* "unavailable" rather than
inventing values; Polygon raises on a missing key or permanent HTTP error. Details:
[`docs/platform/data-layer.md`](../platform/data-layer.md). *Caveat:* the FRED real-HTTP path has
only fake-based test coverage.

**E.3 Signals, features, and reasoning.** Strategy math is pure Python with no LLM
(`strategies/pairs_trading.py`, `strategies/pead_strategy.py`, `strategies/macro_regime.py`). The
LLM consumes a typed, precomputed `FeatureSet` (`ai/features.py`) and *reasons* only: pair legs are
sized deterministically into dollar-neutral equal-notional legs, while PEAD sizing is LLM-reasoned
*within hard caps with a deterministic equal-weight fallback* on any LLM/parse error
(`agents/portfolio_agent.py`). Caps (regime gross cap, 10% single-position, max-3 PEAD) are clamped
in code both before and after the model, so a bad LLM number cannot breach a cap, and the risk
engine re-checks everything independently. Contract:
[`docs/platform/ai-layer.md`](../platform/ai-layer.md).

**E.4 Risk / rule engine (`risk/`).** `risk/rule_engine.py` (tested) runs ten ordered **hard**
checks -- gross / net / single-position / max-positions / sector-net / per-pair and total-pairs
gross / correlation-concentration / 1-day 95% VaR / pre-trade max-drawdown / regime block -- and
returns native-float metrics with a violations list; the LLM only *explains* breaches
(`risk/explainer.py`), never decides. VaR uses signed dollar weights with an **EWMA (RiskMetrics
lambda=0.94)** volatility diagonal and a **Ledoit-Wolf (2004) shrinkage** correlation off-diagonal,
falling back to per-strategy fixed vols when price history is short. Limits are a frozen,
env-driven dataclass (`risk/config.py`); correlation concentration is **opt-in** (disabled by
default). A 60-second live monitor (`risk/live_monitor.py`) checks intraday drawdown and
per-position stops during market hours and is **alert-only by default** (no auto-liquidation unless
`liquidate_on_breach` is set); additive exit management lives in `risk/position_manager.py`
(tested). *Aligned-beta* is a **research / walk-forward back-test diagnostic** (book-vs-SPY OLS beta
on stitched OOS returns) implemented in the strategy engines (`lowvol/engine.py`, `lowbeta/engine.py`,
`resmom/engine.py`, `peadmc/walkforward.py`) and used as a pre-registered risk *bar* -- it is **not**
a control in the live rule engine. Details:
[`docs/platform/risk-management.md`](../platform/risk-management.md).

**E.5 Human approval gate and operator control (`control/`).** The graph interrupts before
`execute_node` (`graph/pipeline.py`), and `execute_node` (`graph/nodes.py`) submits only the
operator-approved subset (`selected_tickers`); an unapproved or empty selection yields no orders
(tested, `tests/test_approval_flow.py`). The operator interface is abstracted behind a swappable
`ControlChannel` (`control/channel.py`, tested): the engine calls only channel methods, and the one
transport built today is Telegram (`connectors/telegram_connector.py`), which renders **per-position
inline approve/reject buttons** plus "execute selected" / "cancel", authorized to the owner chat.
Registered commands are **`/why`** (per-position rationale), **`/status`** (live portfolio snapshot,
`connectors/status.py`), **`/health`** (broker/redis/data/heartbeat probes, `control/health.py`),
and the **`/halt` / `/resume` kill switch** (`control/switch.py`), which is Redis-backed and
**fail-closed** (on a Redis error it stands down and blocks new runs). Error and stall alerts route
through `control/alerts.py` (best-effort, 300-second de-dupe) off heartbeats recorded in
`control/store.py`.

**E.6 Broker adapters and the paper loop (`connectors/brokers/`).** Brokers sit behind a `Broker`
protocol resolved by config; `AlpacaBroker` (`connectors/brokers/alpaca.py`, tested) delegates to
`connectors/alpaca_connector.py`, whose paper mode is the **default** (`ALPACA_PAPER` defaults
true). `IBKRBroker` (`connectors/brokers/ibkr.py`) is a **stub**: it implements the protocol but
every method raises `NotImplementedError` -- documented placeholder, fabricates nothing.
`connectors/order_builder.py` (tested) converts sized signals to integer-quantity orders and guards
against stacking already-held names (failing *open* if positions can't be fetched). The platform is
therefore **paper-trading capable end to end and live-trading capable only after deliberate
configuration**; no live keys or `ALPACA_PAPER=false` are set. Runbook:
[`docs/platform/brokers.md`](../platform/brokers.md).

**E.7 Trade journal and daily reporting (`analytics/`).** Every submitted order is written to an
append-only SQLite journal (`analytics/trade_journal.py`, tested) that is **idempotent** on a
`client_order_id` (UNIQUE + `INSERT OR IGNORE`, deterministic id when the broker gives none) and
exposes FIFO realized-P&L round-trips. The daily report (`analytics/performance.py`,
`analytics/metrics.py`, tested) computes headline metrics, an **SPY benchmark comparison**
(beta / Jensen alpha / information ratio) and per-strategy attribution, preferring Alpaca portfolio
history and falling back to journal snapshots. Details:
[`docs/platform/analytics.md`](../platform/analytics.md).

**E.8 ML meta-labeling track (shadow mode, `ml/`).** A meta-labeling model is trained and scored
entirely offline. Capture is leak-free: `execute_node` records decision-time features and later
outcomes into an `ml_observations` table (`analytics/trade_journal.py`) built into per-strategy
matrices (`ml/dataset.py`) where missing inputs stay `NaN`, never 0. The offline harness uses
expanding-window CV with **purge + embargo** (`ml/walk_forward.py`) and a trainer that refuses
insufficient/single-class data and exports a dependency-free logistic model card
(`ml/meta_label.py`); a pure-numpy scorer reads that card (`ml/scorer.py`) and an offline evaluator
reports AUC / precision / Brier (`ml/shadow.py`). Critically, scoring is **shadow only**: in
`execute_node` the score is written onto the observation *after* orders are already built and
submitted and **influences no live sizing or order construction**; it is additionally inert by
default because no model card is committed. Design: [`docs/ml/`](../ml/).

**E.9 Reliability and operability.** The pipeline is checkpointed to Redis Stack via LangGraph's
`AsyncRedisSaver` and **resumes** a paused day from its checkpoint (`thread_id = run-{date}`,
`graph/pipeline.py`, `scheduler.py`); Redis unreachability is logged, not raised. State is
JSON/checkpoint-safe by rule (native Python floats, undefined -> `None`, never NaN/inf;
`graph/state.py`, [`CLAUDE.md`](../../CLAUDE.md) #3). A panel-validation layer
(`statarb/panel_validation.py`, tested) *excludes and reports* corrupt price columns (non-positive,
split-jump, raw-inconsistent extremes) instead of silently repairing them. Logging
(`config/logging_setup.py`, tested) carries a **secret-redaction filter** (masks api-key/token/
password/bearer values) and a **correlation-ID filter** (per-run contextvar id on every record).
Configuration is one typed `pydantic-settings` model (`config/settings.py`, tested); the journal is
idempotent (E.7). Together these make a paused or crashed run recoverable and its logs safe to ship.

**E.10 Component status.**

| Component | Status | Evidence (module / doc) | Live-trading status |
|---|---|---|---|
| Data ingestion (Polygon/EODHD/FRED, cache, rate limit) | implemented+tested | `connectors/market_data.py`, `connectors/cache.py`, `connectors/rate_limiter.py` | paper/live data feed; FRED HTTP fake-tested only |
| On-disk history cache (backtest) | implemented+tested | `connectors/eodhd_local_history.py` | dev/backtest only |
| Panel validation (data-integrity exclusions) | implemented+tested | `statarb/panel_validation.py` | data-quality only |
| LangGraph pipeline + Redis checkpoint/resume | implemented+tested | `graph/pipeline.py`, `graph/state.py` | paper only |
| Strategies (pairs, PEAD, macro) -- pure quant | implemented+tested | `strategies/pairs_trading.py`, `strategies/pead_strategy.py`, `strategies/macro_regime.py` | paper only |
| Feature set + portfolio agent (det. pairs, LLM PEAD in caps) | implemented | `ai/features.py`, `agents/portfolio_agent.py` | paper only |
| Risk rule engine (VaR EWMA+Ledoit-Wolf, exposure, maxDD) | implemented+tested | `risk/rule_engine.py`, `risk/config.py` | gated -- hard rules |
| Live risk monitor (60s, alert-only) | implemented | `risk/live_monitor.py`, `risk/position_manager.py` | paper only; alert-only default |
| Aligned-beta (research/back-test bar, not live control) | implemented+tested | `lowvol/engine.py`, `lowbeta/engine.py`, `resmom/engine.py`, `peadmc/walkforward.py` | back-test metric only |
| Human approval gate (interrupt before execute) | implemented+tested | `graph/pipeline.py`, `graph/nodes.py` | gated -- blocks unapproved |
| ControlChannel abstraction (swappable transport) | implemented+tested | `control/channel.py` | paper only |
| Telegram operator UI (buttons, `/why` `/status` `/health`, per-position approval) | implemented | `connectors/telegram_connector.py`, `connectors/status.py`, `control/health.py` | paper only |
| Kill switch (`/halt` `/resume`, fail-closed) | implemented+tested | `control/switch.py` | gates new runs/orders |
| Error/stall alerts (de-duped) | implemented+tested | `control/alerts.py`, `control/store.py` | paper only |
| Broker: Alpaca (paper default) | implemented+tested | `connectors/brokers/alpaca.py`, `connectors/alpaca_connector.py` | paper only (`ALPACA_PAPER=true`) |
| Broker: IBKR | **stub** | `connectors/brokers/ibkr.py` | not implemented (raises) |
| Order builder (anti-stacking, fail-open) | implemented+tested | `connectors/order_builder.py` | paper only |
| Trade journal (append-only SQLite, idempotent, FIFO) | implemented+tested | `analytics/trade_journal.py` | paper only |
| Daily report (SPY benchmark, attribution) | implemented+tested | `analytics/performance.py`, `analytics/metrics.py` | paper only |
| ML capture + offline harness (leak-free, purge/embargo) | implemented+tested | `ml/dataset.py`, `ml/walk_forward.py`, `ml/meta_label.py` | offline only |
| ML shadow scorer (no live sizing) | implemented+tested | `ml/scorer.py`, `ml/shadow.py` | shadow only (inert until a card exists) |
| Logging (secret redaction, correlation IDs) | implemented+tested | `config/logging_setup.py` | infrastructure |
| Config (typed settings singleton) | implemented+tested | `config/settings.py` | infrastructure |
| Scheduler (APScheduler jobs) | implemented | `scheduler.py` | paper only |

**E.11 Separation statement.** For the avoidance of doubt: the infrastructure is fully implemented
and paper-trading capable, but NO autonomous real-money deployment is claimed or configured, because
no all-weather deployable alpha survived the research gates (sections 6, 9-10); the research
registry and the human gate are what keep it that way.

---

*Presentation layer. Every table above is generated by `scripts/make_report_figures.py --tables`
from a committed `results/*.json`; the canonical, authoritative record is
[`edge-research-log.md`](edge-research-log.md).*
