# Eleven Pre-Registered Negatives: A Systematic Search for a Deployable Market-Neutral Edge

**An end-of-phase project report.**
Canonical record: [`edge-research-log.md`](edge-research-log.md) (sections 1-14).
One-page verdict: [`RESEARCH_SUMMARY.md`](RESEARCH_SUMMARY.md).
Every quantitative claim below traces to a committed `results/*.json` artifact, named inline;
the 2D figures are in [`figures/report/`](figures/report/); the interactive gallery is linked in
the Conclusion. This document is a *presentation layer* -- it restates no result, threshold, or
verdict differently than the log records it.

---

## 1. Abstract

This report documents a paper-first quantitative research platform and the eleven pre-registered
"family tests" run on it in search of a deployable, all-weather, market-neutral equity edge. Each
test fixed its hypothesis, universe, walk-forward geometry, and pass/fail bars in a committed
`params` file *before* any backtest, and reported its verdict against those bars with no
post-hoc threshold moves. Six closed-universe families (pairs, PCA stat-arb, PEAD long, PEAD
short, betting-against-beta, residual momentum) were followed by a point-in-time (PIT),
survivorship-free extension: two strictly-unseen replications, one survivorship-delta
experiment, and two new hypotheses (defensive low-volatility, small/mid-cap PEAD under a
realistic cost model), the latter three gated by a Deflated-Sharpe-Ratio anti-p-hacking rule.
The outcome is **eleven completed family tests and zero all-weather deployable survivors**. The
single positive result -- a market-neutral short-PEAD book (Sharpe 1.32) -- is real but
bull-conditional and could not be validated out of sample. The negatives cluster into three
failure archetypes: **no signal** (arbitraged away or never there), **hidden beta** (real P&L
that is market exposure, not alpha), and **uncapturable** (a genuine signal erased by realistic
costs). The contribution is methodological: a reproducible protocol whose honest negatives, cost
frontier, and disclosed data-integrity incidents establish what does *not* survive at this data
resolution.

---

## 2. Introduction

**Motivation.** Published equity-market anomalies are abundant, but a large fraction decay or
vanish once subjected to out-of-sample data, market-neutrality, regime stress, and realistic
transaction costs (McLean & Pontiff 2016; Harvey, Liu & Zhu 2016). A research operator with a
retail-grade data plan and a single pair of hands faces the same wall: the question is not "can I
find a backtest that looks good" but "can I find an edge that survives the disciplines that make
a backtest trustworthy." This project builds the disciplines first and then applies them,
adversarially, to a curated set of well-documented anomalies.

**Research questions.** The program is organised around three sequential survival tests:

- **RQ1 -- Does a documented anomaly survive market-neutrality?** When the reassuring
  near-zero beta of a long-biased book is measured *correctly* and the book is hedged to true
  neutrality, does the edge remain? (Sections 3, 4, 8, 13.)
- **RQ2 -- Does it survive regimes?** Held across a real bear leg and below-trend markets, is the
  net-of-market P&L still positive, or is it a bull-conditional phenomenon? (Sections 4-7,
  10-13, plus every regime gate.)
- **RQ3 -- Does it survive realistic costs?** In the illiquid tail where anomalies are strongest,
  does a participation-capped, ADV-based cost model leave any net alpha? (Section 14.)

**Contribution.** (i) A reproducible, pre-registration-first backtesting protocol with a
committed trial ledger and a Deflated-Sharpe-Ratio gate; (ii) eleven honest family verdicts, each
traceable to a committed artifact; (iii) a measured **cost frontier** for post-earnings drift in
small/mid caps; and (iv) a candid account of the data-integrity incidents encountered and the
permanent validation layer built in response -- presented as a strength of the process, not
hidden. No claim of a deployable edge is made; the deliverable is a defensible map of negatives.

Figure [F1](figures/report/F1_test_ledger_timeline.png) summarises the eleven completed tests and
their verdicts from `results/test_ledger.json`.

---

## 3. Related work

**Per-family primary literature** (as cited in the registration memos and log):

- *Pairs / cointegration* (section 1): Engle-Granger cointegration as the spread-construction
  method.
- *Statistical arbitrage* (section 2): Avellaneda-Lee-style PCA residual reversal.
- *Post-earnings-announcement drift* (sections 3-4, 10, 14): Ball & Brown (1968); Bernard &
  Thomas (1989, 1990); Foster, Olsen & Shevlin (1984); Hirshleifer, Lim & Teoh (2009). The
  crux counter-cite for the cost test is **Chordia, Goyal, Sadka, Sadka & Shivakumar (2009)** --
  PEAD is concentrated in the most illiquid names and is largely eliminated by realistic costs.
- *Betting-against-beta* (section 8): Black (1972); Frazzini & Pedersen (2014); Asness, Frazzini
  & Pedersen (2014, within-industry); honest counter-cite Novy-Marx & Velikov (2022).
- *Residual / idiosyncratic momentum* (section 9, 11): Blitz, Huij & Martens (2011); Grundy &
  Martin (2001); Gutierrez & Pirinsky (2007).

**Methodology literature.** The anti-overfitting posture follows **McLean & Pontiff (2016)**
(post-publication decay), **Harvey, Liu & Zhu (2016)** (multiple-testing inflation of "discoveries"),
and is operationalised through the **Deflated Sharpe Ratio** of **Bailey & Lopez de Prado (2014)**,
which penalises a Sharpe estimate by the number of trials and the non-normality of returns. The
DSR is applied as a hard gate in the PIT phase (sections 12-14).

---

## 4. Data

**Sources.** Daily US equity prices from Polygon (`adjusted=true`, split-only) for the
closed-universe phase, and from EODHD (EOD + splits + earnings calendar) for the PIT phase; EPS
actual/consensus from the EODHD earnings calendar; risk-free and macro series from FRED. All
prices are consumed point-in-time via `get_closes_asof` / `get_bars_asof`; no forward fill, no
fabricated values (`connectors/`).

**Pricing convention (a first-class methodological choice).** Polygon `adjusted=true` is
**split-only** (returns exclude dividends); EODHD `adjusted_close` is **total-return** (splits +
dividends). Sections 1-9 use split-only prices, which understate long-payer returns and
undercharge shorts, partly netting in dollar-neutral books; the July-2026 dividend-treatment
methods addendum discloses this and its direction (it may somewhat flatter the section-4
short-PEAD GO). The convention ruling going forward: replications of a section-1-9 hypothesis
stay split-only (only the window varies); *all new hypotheses register total-return as primary*
(sections 13-14). The EODHD/Polygon trust gate matched every dividend payer to 0.000000 under
split-only (`results/eodhd_vs_polygon_validation_splitonly.json`); spinoffs are treated as
split-like per ruling R2.

**PIT universe construction.** The closed-universe phase uses `data/statarb_universe.txt`
(~455 current large-caps -- survivorship-biased, disclosed). The window is registered as the
longest span the data plan serves, measured by a committed probe *before* the first backtest: the
Polygon plan denied pre-2022 history, fixing the start at 2022-01-01
(`results/polygon_history_probe.json`) -- a predominantly bull period with a single real bear leg
(2022). The PIT phase (sections 12-14) replaces this with a **survivorship-free, episode-keyed**
universe: quarterly membership snapshots (dated Q, effective for Q+1; `pituniverse/membership.py`)
with delisted names included and dollar-volume tiers (tier1 large through tier3 small-cap). A name
is tradeable on date d iff it is in the snapshot effective for d -- no look-ahead. Sections 12/13/14
use PIT tier1 / tier1+2 / tier2/3 respectively (`results/universe_manifest.json`,
`results/pit_universe_build_registration_2026-07.json`).

**4.1 Data-integrity incidents (disclosed).** Three incidents are recorded in full because the
process that caught them is part of the contribution:

1. *Beta-alignment bug (section 3).* A benchmark-comparison routine positionally zipped two
   de-phased date series, destroying the covariance and printing a spurious beta ~= 0.00.
   Recomputing beta with PIT SPY aligned to each stitched date gave +0.34 -- turning the PEAD
   long "market-neutral GO" into a bull-beta NO-GO. The reassurance was an artifact.
2. *Total-return underflow glitch (sections 13, 14).* A minority of names carry a total-return
   `adjusted_close` that underflows to ~0.001 versus a much larger median; sizing at that price
   buys a colossal share count and blows up the book. It first corrupted C1 (fold-level returns
   of -20,557%) and then C2 (~6.5% of tier2/3 names). The response was a **permanent, tested
   panel-validation layer** (`statarb/panel_validation.py`): a name whose series fails a
   physical-bounds check (non-positive, off-median beyond a raw-cross-consistency rule, or a
   beyond-split jump) is *excluded and reported*, never silently repaired. The layer is a no-op
   for clean split-only prices, so sections 1-12 are unchanged; it excludes 376 corrupt-price
   names in C2 (`results/peadmc_excluded_names.json`).
3. *Gross-cap amendment (section 14).* The C2 registration omitted a gross-exposure cap
   (mirroring the large-cap engine's uncapped default); on ~80k tier2/3 events this produced
   ~8x unintended leverage. A director-approved amendment set `MAX_GROSS_EXPOSURE = 1.0`
   (fully invested), with both values recorded; it moves no verdict bar and the NO-GO holds under
   every version (`results/peadmc_wf_pre_grosscap.json` vs `results/peadmc_wf.json`).

Each incident was fixed, disclosed, and re-run with both the pre-fix and post-fix artifacts
preserved -- the honest treatment, not a silent correction.

---

## 5. Methodology

**Pre-registration protocol.** For every family, the hypothesis, universe, signal, construction,
walk-forward geometry, cost model, and numeric pass/fail bars are fixed in a committed `params`
module (e.g. `lowbeta/params.py`, `resmom/params.py`, `lowvol/params.py`, `peadmc/params.py`)
*before* the first run. Improving an implementation and re-testing against the *same* bars is
legitimate; moving a bar after seeing a result is not. Code-correctness changes are committed with
their reason and both values recorded.

**Walk-forward and embargo.** Rolling in-sample / out-of-sample folds (train 252 / test 126 / step
126 days; a 5-day purge/embargo from section 8 onward). In-sample selects the grid combination by
net Sharpe; out-of-sample is evaluated once on the selected combo and stitched into one curve that
the bars judge. Event strategies use entry-date fold attribution so a trade is scored in exactly
one fold with no double counting.

**Gates.** Beyond the return bars (net Sharpe > 0.3, profit factor > 1.05, %positive windows > 60,
max drawdown within a family-specific bound), the market-neutral families add an **aligned-beta
gate** (|point-in-time beta vs SPY| < 0.15) computed on the stitched OOS returns, and a **regime
gate** (all-weather requires SPY-below-200-day-MA net Sharpe >= 0, with pre-declared calendar
legs). The PIT phase adds the **DSR ledger gate**: the trial count increments at registration
(not at result time, to block reporting only winners), and a GO additionally requires DSR >= 0.95
at that count (`results/test_ledger.json`, `dsr-rule.md`).

**ADV cost model (RQ3).** Section 14 charges, per side,
`cost = half_spread(tier) + k * sqrt(participation)`, with `participation = order$ / ADV$`,
`ADV$` the trailing-21-day median dollar volume, `half_spread` a fixed per-tier estimate (t1 5,
t2 15, t3 40 bps), and a hard **participation cap** (an order exceeding 10% of ADV is sized down).
A 2x-spread / 2x-impact stress column is reported alongside (`peadmc/params.py`, `peadmc/costs.py`).

**Stopping rules.** One run per hypothesis per window; on a fail, a single pre-declared robustness
table is reported and the verdict is not revisited -- no sweeps. Section 7 is the canonical
example: a salvage filter was tested with anti-cherry-pick guards and, per the pre-committed rule,
turned into a documented "stop and pivot."

---

## 6. Results

Each subsection maps to a log section; numbers are as recorded there. The verdict matrix
[F2](figures/report/F2_verdict_matrix.png) shows the pre-registered bars for the four
five/six-bar families at a glance.

### 6.1 Pairs trading -- NO EDGE (section 1)
Z-score reversion on cointegrated pairs. Walk-forward OOS net Sharpe **-0.87**, profit factor
0.48, net return -1.97%, max drawdown -2.24% -- and negative in-sample too, so this is the
*absence* of an edge rather than overfitting; loss concentrated in one pair (NVDA/AMD) whose
break-exit whipsawed. `results/pairs_walkforward.json`.

### 6.2 Statistical arbitrage (PCA residual reversal) -- NO-GO (section 2)
Dollar-neutral reversal on PCA-residualised returns. Walk-forward OOS gross Sharpe **-0.72**, net
Sharpe **-0.99**, net return -13.90%, %positive windows 41.7%: in-sample folds collapsed
out-of-sample -- the classic overfit signature of a daily large-cap edge arbitraged away.
`results/statarb_walkforward.json`.

### 6.3 PEAD long -- NO-GO net of market (section 3)
Signed-EPS-surprise drift, long side. Unhedged the book is a walk-forward GO (net Sharpe **1.14**,
profit factor 1.42, +42.3%, %positive 85.7%). But the corrected aligned beta is **+0.34**, and a
beta-1 SPY hedge collapses it to net Sharpe **-0.56** / -14.9%; event-level market-adjusted CAR
for positive-surprise names is -0.60% (t ~= -4.5). The "alpha" was the bull carrying a net-long
book -- see [F3](figures/report/F3_pead_long_hedge_collapse.png).
`results/pead_long_walkforward_hedged.json`.

### 6.4 PEAD short -- GO, but bull-conditional (section 4)
The genuine idiosyncratic drift is on the short side. Event-level market-adjusted CAR for
negative-surprise names is **+1.35%** (t +4.98, hold 40); the SPY-hedged market-neutral book is a
GO at net Sharpe **1.32** (PF 1.26, maxDD -5.7%, %positive 85.7%, +27.2%, beta 0.14), and the
dollar-neutral variant reaches 1.35. This is the only deployable-looking market-neutral result in
the program. Its limitation is regime (below) and capacity.
`results/pead_short_walkforward.json`, `results/pead_market_adjusted_car.json`.

### 6.5 Borrow and capacity stress -- robust to borrow (section 5, sub-analysis)
The section-4 book is stress-tested against borrow: a flat-haircut sweep holds the GO from 0 bps
(net Sharpe 1.36) out to >=750 bps (0.68), with no breakeven in range
([F9](figures/report/F9_borrow_stress_sweep.png)); the borrowable bottom-75% alone is a GO (1.26).
Borrow is *not* the binding constraint; capacity (no ADV feed at the time) was the open risk.
`results/pead_short_borrow_stress.json`.

### 6.6 Regime robustness -- not regime-robust, RED FLAG (section 6, sub-analysis)
The section-4 walk-forward OOS begins 2022-12, structurally excluding the 2022 bear. Conditioning
the full-period in-sample book, net Sharpe drops to **0.67**; in the 2022 bear it is **-1.58** and
below SPY's 200-day MA **-0.58**, versus +1.28 in the 2023+ bull
([F4](figures/report/F4_pead_short_regime.png)). The section-4 edge is substantially a bull /
up-trend phenomenon. `results/pead_short_regime_robustness.json`.

### 6.7 Regime filter -- salvage rejected (section 7, sub-analysis)
A 200-day-MA risk-off filter barely moves the book (0.67 -> 0.71) while lifting a passive SPY hold
*more* (0.64 -> 0.74); the pre-committed stopping rule turned this into a documented "stop and
pivot," not another tuning loop. `results/pead_short_regime_filter.json`.

### 6.8 Betting-against-beta, H1 -- NO-GO (section 8)
Sector-neutral, ex-ante beta-neutral low-beta. **All five bars fail**: net Sharpe **-0.59**, PF
0.90, %positive 14.3%, max drawdown -32.0%, aligned beta **-0.28**. The engineered beta-neutrality
failed ex-post -- the book leaked short-market beta in every fold
([F7](figures/report/F7_short_beta_signature.png)) -- with no gross alpha underneath.
`results/lowbeta_bab_walkforward.json`.

### 6.9 Residual momentum, H2 -- NO-GO (section 9)
Market- and sector-residualised 12-2 / 6-1 momentum, dollar-neutral. Three of six bars fail (net
Sharpe **0.23**, PF 1.03, max drawdown -17.4%; %positive 71.4% and beta -0.13 pass, worst month
-5.61% passes). Decisively, a **raw-momentum control matches the residual book** (0.26 vs 0.23) --
the idiosyncratic-drift thesis is unsupported, and there is no cost headroom (300 bps borrow ->
0.03). `results/resmom_walkforward.json`.

### 6.10 PEAD-short replication (unseen 2015-2021) -- NO-GO (section 10)
The section-4 book, re-run on strictly-unseen 2015-2021 EODHD data with only the window changed:
primary hold-40 market-neutral net Sharpe **-0.05**, and the SPY-below-200-day-MA regime gate is
negative in both windows (-0.15 / -0.49) -- bull-conditionality confirmed on a second sample.
`results/pead_short_primary_2015_2021.json`.

### 6.11 Residual-momentum replication (unseen 2015-2021) -- NO-GO (section 11)
The H2 book on unseen data: primary net Sharpe **-0.27**, five of six bars fail, and raw momentum
*beats* residual (-0.20 vs -0.27). Both replications ([F5](figures/report/F5_replication_original_vs_unseen.png))
weakened rather than rescued their edge. `results/resmom_primary_2015_2021.json`.

### 6.12 Survivorship-delta experiment -- immaterial (section 12)
The first survivorship-free PIT test: the section-4 short-PEAD book run on Arm S (delisted
included) vs Arm B (survivor-only). The delta is **immaterial** (Arm S 0.039 vs Arm B 0.107, dS
-0.068) and its sign is *opposite* the hypothesis -- delisted losers add gross short P&L (22.9% of
it) but more tail risk (larger drawdown; [F6](figures/report/F6_survivorship_arm_s_vs_b.png)).
Survivorship is not the lever. `results/pit_pead_short_S_primary.json`,
`results/pit_pead_short_B_primary.json`.

### 6.13 C1 defensive low-volatility, H1b -- NO-GO (section 13)
First PIT hypothesis (DSR N=10): within-sector long-low / short-high total volatility,
dollar-neutral, with |beta| < 0.15 retained as a *gate*. All five bars plus DSR fail: net Sharpe
**0.15**, PF 0.83, %positive 23.8%, max drawdown -94.6%, aligned beta **-0.53** (negative every
fold, constant-sign -- the section-8 leak signature; [F7](figures/report/F7_short_beta_signature.png)),
DSR 0.00. The book is counter-cyclical (all-weather gate +0.57) but earns it by being
short-market, not market-neutral -- **short-beta in disguise**. Under the frozen validation layer
it reproduces to -0.90 (NO-GO either way). `results/lowvol_wf.json`,
`results/lowvol_wf_post_validation_layer.json`.

### 6.14 C2 small/mid-cap PEAD under an ADV cost model -- NO-GO (section 14)
The adversarial cost test (DSR N=11): tier2/3 hedged-long PEAD, judged net of the ADV model. The
drift is **real gross** (Sharpe **0.30**, +41.4%, and the hedge is clean at beta -0.01) but the
realistic cost model roughly **halves** it to net Sharpe **0.14** / +10% -- below the 0.3 bar,
38.1% positive windows, and negative under the 2x-cost stress (-0.01). The participation cap never
binds at $100k (0/5,448 fills), so **costs, not capacity, are the killer** at this size. The
gross-to-net gap ([F8](figures/report/F8_c2_gross_vs_net.png)) *is* the finding -- Chordia et al.
(2009) confirmed on our data. `results/peadmc_wf.json`.

### 6.15 Synthesis -- three failure archetypes
The negatives are not a uniform blur; they fall into three mechanisms:

- **No signal** (arbitraged away or never there): pairs (section 1), stat-arb (section 2),
  residual momentum (sections 9, 11, where raw beats residual), and the no-alpha-underneath
  component of BAB (section 8).
- **Hidden beta** (real P&L that is market exposure): PEAD long (section 3, +0.34), BAB (section 8,
  -0.28 every fold), C1 low-vol (section 13, -0.53), and the regime-conditional PEAD-short (the
  short edge is a bull/up-trend phenomenon, sections 4-6).
- **Uncapturable** (real signal erased by costs): C2 small/mid-cap PEAD (section 14) -- the drift
  exists gross and dies on realistic costs; capacity remains the unresolved gate on the
  otherwise-genuine short-PEAD signal.

The verdict wall panel S2 and regime landscape S3 of the interactive gallery render this synthesis
in three dimensions.

---

## 7. Robustness and threats to validity

**Stress columns.** Every deployable-adjacent verdict carries pre-declared stress: borrow to
>=750 bps (section 5, [F9]), 300-bps-borrow / 10-bps-slippage columns for the beta and momentum
books (sections 8-9, 11), and a 2x-spread / 2x-impact column for C2 (section 14). None rescues a
fail; each confirms a pass is not knife-edge.

**Dual-pipeline C1 (section 13).** C1 is reported under two independent data-cleaning pipelines --
the interim NaN-mask fix (net Sharpe +0.15, as-recorded) and the frozen exclude-and-report
validation layer (-0.90). The verdict (NO-GO, aligned beta ~= -0.5) is invariant across both,
which is the point: the finding is a property of the strategy, not the cleaning.

**Survivorship arms (section 12).** The survivorship question is answered by construction (Arm S
vs Arm B on the same ranking), not by assertion; the delta is immaterial and its sign disciplines
the intuition.

**Remaining caveats (disclosed, not resolved).** (i) The closed-universe window is a single bull
regime with one in-sample bear; (ii) sector labels in the PIT phase come from a current EODHD
snapshot, not a point-in-time classification; (iii) borrow for tier2/3 shorts is *unmodelled*
reality (hence the hedged-long headline for C2); (iv) capacity for the short-PEAD edge is
unmeasured at deployable AUM; (v) this is a single-operator program with no external referee --
the pre-registration ledger and committed artifacts are the substitute for independent
replication, not equivalent to it.

---

## 8. Discussion

Eleven honest negatives are themselves a result. At this data resolution (daily closes, retail
plans, one operator), the documented anomalies tested here do *not* clear the joint bar of
market-neutrality, regime-robustness, and realistic cost -- which is consistent with, and a
concrete instance of, the post-publication decay literature (McLean & Pontiff 2016) and the
multiple-testing critique (Harvey, Liu & Zhu 2016). The DSR gate makes the multiple-testing cost
explicit: with eleven trials on largely overlapping data, a nominally attractive Sharpe must clear
a materially higher hurdle, and none does (DSR 0.00 for both C1 and C2).

The **cost frontier** is the most transferable finding. C2 measures, rather than assumes, where
post-earnings drift stops being capturable: the signal is genuinely present gross (Sharpe 0.30)
and is halved to sub-bar net by a participation-capped ADV model, with the cap not even binding at
$100k -- i.e. spreads and impact, not capacity limits, do the damage in the illiquid tail. This is
exactly the Chordia et al. (2009) prediction, now quantified on this platform's data.

The **hidden-beta archetype** recurs often enough to be a lesson about tooling, not just
strategies: three separate books (PEAD long, BAB, low-vol) reported a reassuring near-neutral beta
that a correctly-aligned, point-in-time computation overturned. A measurement bug that flatters
you is more dangerous than one that alarms you; the platform now computes aligned beta as a
first-class gate everywhere.

---

## 9. Conclusion and future work

The search produced no all-weather deployable edge across eleven pre-registered family tests. The
one genuine market-neutral signal (short-side PEAD) is bull-conditional and capacity-unproven; the
one genuine illiquid-tail signal (tier2/3 PEAD) is real gross and uncapturable net. That is a
clean, defensible map of where the edges are *not*.

**Future work** is a data-capability roadmap, not another closes-only backtest: (i) **point-in-time
fundamentals** (to test quality/accruals without look-ahead), (ii) a **borrow/locate feed** (to
close the short-side capacity and financing gate honestly), (iii) **point-in-time sector
classification** (to remove the current-snapshot caveat), and (iv) an **observation-notebook
track** that records live, un-traded signal behaviour to accumulate genuinely out-of-sample
evidence over time. Each would convert a current caveat into a testable gate.

An interactive companion to this report -- eleven stitched equity ribbons, the verdict wall, the
regime landscape, the fold field, and the C2 cost grid, all rotatable and hover-inspectable -- is
provided as the **[Interactive results gallery](showcase/index.html)** (`docs/showcase/index.html`).
It is a presentation supplement; the canonical record remains `edge-research-log.md`.

---

## 10. Appendices

### Appendix A -- Full verdict table (11 completed family tests)

| # | Sec. | Family | Pre-registered headline bar(s) | Result (as recorded) | Verdict |
|---|---|---|---|---|---|
| 1 | 1 | Pairs (z-score reversion) | Sharpe>0.3, PF>1.05, %pos>60, maxDD<=25% | WF net Sharpe -0.87, PF 0.48, -1.97% | **NO EDGE** |
| 2 | 2 | Stat-arb (PCA residual) | + gross Sharpe>0.5, maxDD<=15% | WF net -0.99 / gross -0.72, %pos 41.7% | **NO-GO** |
| 3 | 3 | PEAD long | + survive net of market | unhedged 1.14 -> hedged -0.56 (beta +0.34) | **NO-GO net of market** |
| 4 | 4 | PEAD short | + survive net of market | market-neutral net Sharpe 1.32 (bull OOS) | **GO but bull-conditional** |
| 5 | 8 | Betting-against-beta H1 | Sharpe>0.3, PF>1.05, %pos>60, maxDD<=15%, \|beta\|<0.15 | -0.59, PF 0.90, %pos 14.3%, beta -0.28 | **NO-GO** (5/5 fail) |
| 6 | 9 | Residual momentum H2 | + worst OOS month > -8% | 0.23, PF 1.03, maxDD -17.4%; raw beats residual | **NO-GO** (3/6 fail) |
| 7 | 10 | PEAD-short replication (2015-21) | same section-4 bars | net Sharpe -0.05; regime gate negative | **NO-GO** |
| 8 | 11 | Resid-mom replication (2015-21) | same section-9 bars | -0.27; raw beats residual | **NO-GO** |
| 9 | 12 | Survivorship-delta experiment | \|dS\|<0.3, no sign flip | Arm S 0.039 vs Arm B 0.107, dS -0.068 | **IMMATERIAL** |
| 10 | 13 | C1 low-volatility (H1b) | + \|beta\|<0.15, DSR>=0.95 (N=10) | 0.15, maxDD -94.6%, beta -0.53, DSR 0.00 | **NO-GO** (5/5 + DSR) |
| 11 | 14 | C2 tier2/3 PEAD (ADV cost) | + net of ADV, DSR>=0.95 (N=11) | net 0.14 (gross 0.30), beta -0.01, DSR 0.00 | **NO-GO** |

Sections 5-7 are robustness sub-analyses of the section-4 book and do not increment the count.

### Appendix B -- Trial ledger and DSR

`results/test_ledger.json`: `n_completed_family_tests = 11`, `n_registered_family_tests = 11`,
`next_registration_trial_count = 12`. The DSR rule (Bailey & Lopez de Prado 2014) increments the
trial count at registration; C1 was evaluated at N=10 and C2 at N=11, both returning DSR 0.00
against the 0.95 gate. See `dsr-rule.md`.

### Appendix C -- Reproduce commands

Figures and gallery (this report):
```
venv/bin/python scripts/make_report_figures.py             # F1-F9 -> docs/figures/report/
venv/bin/python scripts/make_report_figures.py --showcase  # docs/showcase/index.html
```
C1 (section 13) and C2 (section 14) backtests:
```
BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
  venv/bin/python scripts/backtest_lowvol_wf.py --start 2015-01-01 --end 2026-06-30 \
  --json results/lowvol_wf.json

BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
  venv/bin/python scripts/run_prefetched.py scripts/backtest_peadmc_wf.py \
  --start 2015-01-01 --end 2026-06-30 --json results/peadmc_wf.json
```
Per-family reproduce commands are in each log section's Reproduce line
(`docs/edge-research-log.md`) and `results/README.md`.

### Appendix D -- Glossary

- **Aligned beta** -- point-in-time beta vs SPY computed on stitched OOS returns with dates
  aligned (the corrected version; see section 3 incident).
- **All-weather gate** -- requires SPY-below-200-day-MA net Sharpe >= 0.
- **DSR** -- Deflated Sharpe Ratio; a Sharpe estimate penalised for trial count and non-normality
  (Bailey & Lopez de Prado 2014); GO requires DSR >= 0.95.
- **Episode-keyed PIT membership** -- a name is tradeable on date d iff in the snapshot effective
  for d's quarter; delisted names included; no look-ahead.
- **Participation cap** -- an order sized down so it does not exceed 10% of trailing-21-day ADV.
- **Split-only vs total-return** -- split-adjusted (dividends excluded) vs fully adjusted
  (dividends included) prices; convention differs by data source (section 4 methodology).
- **Stitched OOS** -- the concatenation of out-of-sample fold returns into one curve that the
  pre-registered bars judge.

---

*Presentation layer. Every number above is read from a committed `results/*.json`; the canonical,
authoritative record is [`edge-research-log.md`](edge-research-log.md).*
