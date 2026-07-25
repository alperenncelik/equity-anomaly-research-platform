# Edge research — executive summary

One-page verdict on the systematic-edge search: **12 completed pre-registered
family tests** — six on a closed ~455-name US large-cap universe (2022-2026),
then replications, a survivorship-delta experiment, two new hypotheses, and a
gross-profitability quality cross-section on a survivorship-free point-in-time
universe (2015-2026) under the Deflated-Sharpe anti-p-hacking rule. Full
narrative + evidence: [`edge-research-log.md`](edge-research-log.md) (sections
1-15); every number traces to a committed JSON in [`../../results/`](../../results/).

## Verdict table

| strategy | pre-registered bars | headline result (net of costs) | verdict |
|---|---|---|---|
| **Pairs** — z-score reversion, 20 hand-picked pairs | Sharpe > 0.3 · PF > 1.05 · %pos > 60 · maxDD ≤ 25% | walk-forward **Sharpe −0.87**, PF 0.48, −2.0% (negative **in-sample too**) | **NO EDGE** |
| **Stat-arb** — PCA residual reversal, dollar-neutral | + gross Sharpe > 0.5 · maxDD ≤ 15% | walk-forward **net −0.99 / gross −0.72** Sharpe, 42% positive windows (IS folds collapsed OOS) | **NO-GO** (overfit) |
| **PEAD long** — signed EPS-surprise drift, diversified WF | + **must survive net of market** | unhedged **GO (Sharpe 1.14)** → hedged **−0.56** (+42% → −15%) | **NO-GO net of market** (bull beta) |
| **PEAD short** — negative-surprise names, SPY-hedged | + must survive net of market | bull-window OOS **GO (Sharpe 1.32)**, borrow-robust to ≥750 bps; but **−1.58 Sharpe in the 2022 bear**, filter salvage rejected | **GO but bull-conditional** — not all-weather |
| **Betting-against-beta (H1)** -- sector-neutral, ex-ante beta-neutral low-beta | Sharpe > 0.3, PF > 1.05, %pos > 60, maxDD <= 15%, aligned \|beta\| < 0.15, regime gate | walk-forward **Sharpe -0.59**, PF 0.90, maxDD 32%, **beta leaked -0.28 short-market every fold** (the "hedge" failed ex-post); no gross alpha underneath | **NO-GO** (all five bars fail) |
| **Residual momentum (H2)** -- sector- + market-residualized 12-2/6-1, dollar-neutral | same bars + worst OOS month > -8% tripwire | walk-forward **Sharpe 0.23**, PF 1.03, maxDD 17.4% (3/6 bars fail; %pos 71%, beta -0.13 and tripwire pass); **raw-momentum control matched the residual book** -- the idiosyncratic thesis unsupported; no cost headroom (300 bps borrow -> 0.03) | **NO-GO** (positive but sub-bar) |
| **PEAD short REPLICATION** (EODHD split_only, unseen 2015-2021 PRIMARY; 2015-2026 secondary diag) -- ruling R1-R4, `replication_registration_2026-07.json` | same section-4 bars, unchanged | headline (market-neutral, hold 40) **Sharpe -0.05 primary** (NO-GO); secondary hold-60 0.41 GO is diagnostic-only and cannot upgrade a primary fail; **R4 SPY-below-200dMA gate NEGATIVE both windows (-0.15 / -0.49)** -- bull-conditional reconfirmed | **NO-GO** (sec. 10) |
| **Residual momentum (H2) replication** (same source/windows) -- `replication_registration_2026-07.json` | same section-9 bars, unchanged | **Sharpe -0.27 primary** (5/6 bars fail; **raw BEATS residual** -0.20 vs -0.27), -0.10 secondary; counter-cyclical (R4 all-weather label) but bars fail; low-n 2020 leg flips sign +3.77 -> -2.41 | **NO-GO** (sec. 11) |
| **Defensive low-volatility (C1 / H1b)** -- PIT tier1+2 total-return 2015-2026, total-vol sort, dollar-neutral, `|beta|` gate, DSR N=10 (`lowvol/params.py`) | Sharpe > 0.3 - PF > 1.05 - %pos > 60 - maxDD <= 15% - `\|beta\|` < 0.15 - DSR >= 0.95 | **Sharpe 0.15**, PF 0.83, %pos 24%, maxDD -94.6%, **aligned beta -0.53 (short-beta EVERY fold -- the section-8 leak signature)**; all-weather gate passes (+0.57) but the book is short-market, not market-neutral; 5/5 bars + DSR fail | **NO-GO** (sec. 13) |
| **Small/mid-cap PEAD (C2, tier2/3)** -- PIT tier2/3 total-return 2015-2026, hedged-long, **ADV cost model** + 10% participation cap, 1.0x gross cap, DSR N=11 (`peadmc/params.py`) | Sharpe > 0.3 - PF > 1.05 - %pos > 60 - maxDD <= 15% - `\|beta\|` < 0.15 (NET of ADV costs) - DSR >= 0.95 | **drift is real GROSS (Sharpe 0.30, +41%) but realistic ADV costs HALVE it to net Sharpe 0.14 (+10%)** -- the gross-to-net gap IS the finding (Chordia et al. 2009 confirmed); 4/5 bars fail (beta -0.01 passes, hedge clean), DSR 0.00, 2x-cost stress negative; participation cap never binds at $100k (costs not capacity) | **NO-GO** (sec. 14) |
| **Gross-profitability quality (Q1)** -- Novy-Marx (2013) (revenue-COGS)/assets, PIT tier1+2 total-return 2015-2026, dollar- + sector-neutral quintile, monthly rebalance, DSR N=12 (`qualfactor/params.py`) | Sharpe > 0.3 - PF > 1.05 - %pos > 60 - maxDD <= 15% - `\|beta\|` < 0.15 - DSR >= 0.95 | **FIRST book to clear all 5 headline bars**: net Sharpe **0.46**, PF 1.08, %pos 81%, maxDD 11.6%, `\|beta\|` 0.04 (clean market-neutral -- mixed-sign beta across folds, NOT the sec-8/13 short-beta leak; all-weather on the legs the window spans); but **DSR 0.028 << 0.95** at N=12 -- a modest, fat-tailed edge (skew -1.40, kurt 20) found late in a multiple-testing program | **NO-GO** (DSR gate; sec. 15) |

**Bottom line: no validated all-weather deployable edge -- six families tested, zero
survivors.** The only survivor net of market (the short-hedged PEAD book) is real but
**bull-conditional** and cannot be OOS-validated in this sample (the walk-forward OOS
contains no bear). Both July-2026 committee hypotheses (betting-against-beta / H1, residual momentum / H2) ran
fully pre-registered -- window fixed by a committed Polygon-depth probe (plan serves 2022+
only), bars in `params.py` before any run, stopping rules honored (no sweeps, no re-runs)
-- and both are honest NO-GOs. The remaining directions all need data the platform lacks
(a second bear of history, point-in-time fundamentals, or volume/ADV), so the next step
is a **data-capability decision, not another closes-only hypothesis.**

**Quality-factor result (2026-07-07, section 15).** The first fundamentals-based cross-section
-- Novy-Marx gross profitability, (revenue-COGS)/assets, on the PIT universe -- is the
**closest near-miss yet.** It is the FIRST book to clear all five headline bars (net Sharpe
0.46, PF 1.08, %pos 81%, maxDD 11.6%, aligned `|beta|` 0.04) and does so honestly: clean
market-neutrality (mixed-sign beta across folds -- not the sections-8/13 short-beta leak) and
all-weather on the legs the 2015-2026 window spans (SPY-below-200dMA +1.23, 2022 +0.97). It
still FAILS the anti-p-hacking gate -- **DSR 0.028 << 0.95 at N=12** -- because the edge is
modest (0.46 annual) and fat-tailed (skew -1.40, kurtosis 20), exactly the profile the
deflated-Sharpe rule is built to reject late in a multiple-testing program. NO-GO, nothing
deployed. The binding constraint is now the return DISTRIBUTION and the trial count, not a
beta leak -- so the honest next step is an out-of-sample confirmation on independent,
longer-history survivorship-free data (a Sharadar-based 1998-2026 replication covering the
2000/2008 bears), separately pre-registered, not a re-run of the frozen config.

**Replication update (2026-07-03, sections 10-11).** With the EODHD entitlement the two
deployable-adjacent books were re-run pre-registered on STRICTLY UNSEEN 2015-2021 data
(split_only pricing, rulings R1-R4). Both are NO-GO and both are WORSE than their original
2022-2026 runs: PEAD-short's headline market-neutral Sharpe falls to -0.05 and the new R4
SPY-below-200dMA regime gate is negative in both windows (bull-conditionality confirmed on
a second sample, not just inferred); residual momentum falls to -0.27 with the raw-momentum
control now BEATING the residual book. The unseen window did not rescue either edge -- it
weakened both. Verdicts above are unchanged; the replications add out-of-sample evidence,
they do not edit any prior section.

**Next phase.** Research continues on a **point-in-time investable universe** (delisted
names included; dollar-volume tiers -- [`pit-universe.md`](pit-universe.md)) with the
**Deflated Sharpe Ratio anti-p-hacking rule in force** (every verdict reports DSR vs the
trial ledger; a GO requires DSR >= 0.95 -- [`dsr-rule.md`](dsr-rule.md)).

**Exploratory update (2026-07-16, OFF-LEDGER -- ledger and verdict table unchanged, N stays
12).** A cheap pre-Sharadar pass tested Cash-Based Operating Profitability (CbOP; Ball et al.
2016, a Kimi-suggested "subsumes profitability + accruals" hypothesis) via a new additive
`cashprof/` harness. Two findings, both off-ledger: (1) **CbOP failed on EODHD** -- three
current working-capital components are structurally absent, and the reduced 3-component version
took raw operating profitability from net Sharpe +0.52 down to **-0.09** (the accrual
adjustment injected noise, the reverse of Ball et al.). (2) More important, a pre-declared
robustness gate on the daily OOS rows shows the whole **profitability cross-section has DECAYED
post-2020** in our universe: sub-period Sharpe (<=2020 -> >=2021) falls raw OP +1.58 -> +0.04,
GP +1.28 -> -0.33, core CbOP +0.76 -> -0.46. This **reinforces the data-capability conclusion**
-- and adds the caveat that the recent-period daily profitability edge appears **gone** at our
scale, so we are **not** funding a powered OP/profitability test. Evidence:
`results/cashprof_{coverage_preflight_full_clean,exploratory_2015plus,op_robustness_2015plus}.json`
(all `exploratory:true, registered:false`); details in the 2026-07-16 addendum of the research
log.

**Exploratory update (2026-07-17, OFF-LEDGER -- ledger and verdict table unchanged, N stays
12).** A follow-up tested a pure investment / asset-growth factor (FF5 CMA / Cooper-Gulen-Schill;
LONG low-growth, SHORT high-growth) on 2015+ via the same `cashprof` harness. Standalone = **NO**
(full-sample net Sharpe **-0.35**), but it is a genuinely distinct dimension from profitability
(corr vs raw OP **-0.29**, vs GP +0.04). The decisive cross-finding: profitability and investment
are **COUNTER-CYCLICAL** -- profitability was strong 2015-2020 and dead post-2020, while
conservative-investment was weak 2015-2020 (sub-A Sharpe -1.80) and recovered post-2020 (sub-B
~0; 2022 +11.2%). 2015-2020 was a growth/quality regime, 2021-2026 (esp. the 2022 rate shock) a
value regime -- so **neither is a persistent all-weather standalone edge in our universe; each is
a regime-conditional bet** that a single-bear sample cannot validate. Decision: **stop standalone
fundamental-factor fishing on the 2015+ sample**; the honest next step is a data-capability
decision (a 2026-07-17 audit found only daily equity+fundamentals immediately testable --
intraday microstructure and PIT-vintage macro are infrastructure projects, not quick tests).
Evidence: `results/cashprof_investment_2015plus.json`,
`results/cashprof_investment_robustness_2015plus.json` (`exploratory:true, registered:false`);
details in the 2026-07-17 addendum of the research log. **Correction (2026-07-18):** Polygon's
current plan does NOT include historical timeframes (the 2015+ aggs endpoint returns HTTP 403
"plan doesn't include this data timeframe"), so historical backtests must be priced with EODHD
(Polygon serves the live bot's recent data only) -- and the intraday-microstructure pivot is
therefore infra AND recurring-data-cost gated (a Polygon plan upgrade), not engineering-only.
EODHD's ~100k-calls/day limit also cannot cover a full event-driven run in one day, hence the
durable-cache multi-day-resume design.

The competing "dirty lens" explanation for the decay was then tested off-ledger and for free
(EODHD fundamentals data-quality forensics, `results/eodhd_fundamentals_quality_2015plus.json`):
recent data is **cleaner, not degraded** -- A (<=2020) vs B (2021-2026) real-filing-date rate
90.4% -> 99.5%, OP-input coverage 88.2% -> 97.2%, mean field coverage 86.2% -> 90.3%. So the
data-quality-artifact hypothesis is **refuted** and the decay is very likely **real alpha loss**
-- which **deprioritizes Sharadar** (with recent data already clean, a longer-history test would
only confirm a now-harvested premium). Net: the daily fundamental cross-section is **exhausted at
our scale** (two counter-cyclical regime findings + this data-quality check), so the standalone
fundamental-factor search is **closed**; the next frontier is a different data class (micro-
structure / macro), an infrastructure decision gated on budget.

**Exploratory update (2026-07-18, OFF-LEDGER -- ledger and verdict table unchanged, N stays 12).**
We measured our OWN realized execution cost from **137 real fills** of the live GP paper book
(2026-07-09..07-14, read-only). Methodological catch: only **105 of 137** fills executed at the
09:30 ET open (where "vs open" is a valid execution proxy); the other 32 filled later, so the
full-sample "vs open" (152 bps) is intraday DRIFT and the verdict uses the at-open subset only.
**At-open one-way execution slippage: median 56 bps, notional-weighted 52 bps (LOWER BOUND);
round-trip ~104 bps.** Our backtests assume 15.2 bps one-way, so **reality is ~3.4x more
expensive**; the overnight microstructure-lite signal's ~35 bps one-way breakeven is exceeded
(~1.5x). Caveats: Alpaca PAPER fills are SIMULATED (fill at the quote -> spread but not
impact/queue, hence a lower bound), and this reflects OUR execution (pre-market DAY market orders
at the open, the most expensive moment) -- so the honest claim is "does not survive OUR CURRENT
execution", not "the effect is not real". Consequences: (1) the **overnight / microstructure-lite
lead is CLOSED** -- a months-long intraday build is not justified (cost of learning: days, not
months); (2) every high-turnover backtest was flattered by the optimistic assumption, which
retroactively **strengthens** the PEAD and short-term-reversal cost-wall NO-GOs (they died even at
optimistic costs); (3) a new **execution-cost-reduction effort is STARTED (not concluded)** --
cutting realized cost ~52 -> ~25 bps would lift every strategy and is directly measurable on the
live GP book (levers: trade away from the open, marketable limit orders, spread-aware name
filtering). Evidence: `results/live_fill_slippage.json` (`exploratory:true, registered:false`);
details in the 2026-07-18 addendum of the research log. **Follow-up (2026-07-21):** an intraday
execution-window profile of the 47 GP names (trades-only spread proxies, Jan-Jun 2026) puts the
09:30 open at ~60 bps composite falling to ~9 bps by early afternoon (cheapest 14:00-15:00, ~51 bps
one-way proxy saving) -- independent corroboration of the ~52 bps at-open figure; a configurable
`execution_mode` shipped (default `market_on_open`, byte-equivalent; options `midday_market` /
`market_on_close`) and the live book runs `midday_market` for the 1 Aug rebalance as a natural
experiment; `results/execution_window_profile.json`, 2026-07-21 addendum of the research log.

**Exploratory update (2026-07-25, OFF-LEDGER -- ledger and verdict table unchanged, N stays 12).**
Having closed the fundamental-factor search, we audited what our EXISTING EODHD entitlement already
serves. Three classes came back: entitled + deep + PIT-usable (insider Form-4 transactions back to
2014-05-06, dated news sentiment back to 2016-02-19, index historical constituents, historical
calendars); entitled but snapshot-only or non-PIT (short interest, REVISED macro series, shallow raw
news); and NOT entitled -- **intraday history 403s on every probe, so EODHD does not relieve the
Polygon intraday paywall and that wall stands**. Insider transactions were the lead taken forward.
EODHD's rich `form4` feed proved unusable (**404 on every delisted name -- survivorship-biased at
the source**, plus ~12k calls of pagination), so we pivoted to **SEC EDGAR's free bulk quarterly
Insider Transactions Data Sets**, where delisted issuers are present by construction and
`ISSUERTRADINGSYMBOL` removes the need for a CIK map (the planned mapping source did not exist -- no
cached EODHD payload retains a CIK). A coverage preflight over 46/46 quarters cleared both
pre-declared floors with margin (**monthly P-buy breadth median 85 vs floor 25; 4,042 non-overlapping
cluster events vs floor 150; PIT gap median 2d, p90 4d**), and flagged that delisted names are 15.7%
of open-market buys but **21.3% of clusters**.

The event study that followed (frozen design, no free parameters: the preflight's cluster definition,
entry at the next open after the cluster becomes publicly knowable, hold 60, SPY-hedged, peadmc's ADV
cost model) found that **the drift is REAL -- event-level market-adjusted CAR-60 +2.47%, t = 4.63 on
3,735 events -- but the pre-declared DECAY GATE FAILS**: net Sharpe **+0.462** in A (entries through
2020, PASS) vs **-0.245** in B (2021 onward, FAIL) against a floor of 0.3 in BOTH halves. Full-sample
hedged net Sharpe 0.215 (unhedged 0.629 but at beta 0.587 -- market exposure, not alpha); the
delisted leg's CAR is **+0.95%, t = 0.91, indistinguishable from zero** (insiders buying into dying
names do not get paid); in the 2022 bear entering events give CAR +0.08%, t = 0.07 and the book
returns net Sharpe -0.50; costs 12.2 bps modeled one-way, 0.165 net Sharpe under the 2x stress, with
the standing caveat that realized cost ran ~3.4x modeled on live GP fills. Consequences: (1) the
**insider cluster-buy lead is CLOSED as a standalone edge** -- no registered test is funded on this
evidence, and alive-only filtering and A-half/regime salvage are **rejected in advance as
cherry-picking**; (2) **META-FINDING** -- post-publication decay is now confirmed on a **third,
mechanistically independent data class** (profitability, investment, insider behaviour), so the
honest generalization is that **PUBLISHED anomalies are exhausted at our scale**, a statement about
crowding and our cost base rather than about any one data class, which further strengthens the
execution-cost-reduction frontier; (3) news sentiment and historical index constituents are **parked,
not pursued** (the former needs vendor-backfill/first-print risk resolved; the latter is
infrastructure value only -- add/delete alpha is long-published and announcement dates are absent).
Evidence: `results/eodhd_entitlement_audit.json`, `results/insider_coverage_preflight.json`,
`results/insider_cluster_exploratory_2015plus.json` (all `exploratory:true, registered:false`);
details, including two disclosed mid-run code corrections that moved no pre-declared bar, in the
2026-07-25 addendum of the research log.

**First PIT result (family test #9, log section 12).** The survivorship-delta experiment
re-ran PEAD-short on the survivorship-free PIT universe vs a survivor-only control: the
primary-window survivorship delta is **IMMATERIAL** (dS = -0.068, both NO-GO), and its sign
is a mild survivorship-*flatter* (the delisted losers add gross P&L but more tail risk),
the OPPOSITE of the hypothesis. **Survivorship is not the lever for PEAD-short** -- the
large-cap null generalizes -- so the program deprioritizes universe expansion for this book.

## Three findings worth remembering

1. **The long "edge" was bull-market beta — and we only caught it by fixing a bug.** The
   walk-forward reported beta ≈ 0 (reassuring). That was a `benchmark_comparison`
   **alignment artifact** — it positionally zipped two de-phased date series and destroyed
   the covariance. Re-computing beta with point-in-time SPY aligned to each stitched date
   gave **+0.34**; hedging the market turned the +42% GO into a −15% **NO-GO**. The "alpha"
   was the bull carrying a net-long book.

2. **The short drift is genuine market-adjusted alpha — but only in up-trends.** Event-level
   market-adjusted CAR for negative-surprise names is **+1.35% (t ≈ 5.0)** at hold 40; the
   hedged short book is a Sharpe-1.3 GO in the bull-window OOS and **robust to borrow** (net
   Sharpe survives to ≥ 750 bps flat; the *borrowable* subset alone is GO). **But** it
   **lost money in the 2022 bear (Sharpe −1.58)** and below SPY's 200-day MA (−0.58): the
   alpha reverses sign when beaten-down names squeeze in a falling market.

3. **The honesty machinery forced the right "no".** The obvious salvage — a 200-day MA
   risk-off filter — was tested with the anti-cherry-pick guards built in: the pre-declared
   200-day window barely moved Sharpe (0.67 → 0.71), 250-day made it **worse** (0.53), only
   150-day helped (1.07 → window-luck), the lift is in-sample day-removal, and the identical
   mask helped **passive SPY more** (0.64 → 0.74) than our book. A pre-committed stopping
   rule turned that into a documented **NO — stop and pivot**, not another tuning loop.

## How this was tested

> - **Pre-registered bars**, fixed before each run, never moved (net Sharpe > 0.3 · PF > 1.05
>   · %positive windows > 60 · maxDD ≤ 25%; the short book adds *survive net of market*).
> - **Walk-forward, no look-ahead** — IS picks params, OOS judges; leakage controlled by
>   entry-date fold assignment + full-hold attribution; point-in-time prices. (Folds are
>   calendar-contiguous — no formal purge/embargo; the entry-date attribution is what stops a
>   trade being scored twice.)
> - **No fabricated numbers** — all figures from pure code; unavailable data (real borrow,
>   dollar-ADV/capacity, VIX) reported **"unavailable"** or as a **labelled proxy/assumption**,
>   never invented.
> - **Net of costs** (commission + slippage; shorts also net of a disclosed borrow haircut).
> - **Additive & offline** — new module + dev script + network-free tests per experiment; the
>   live pipeline is never touched and no prior verdict is edited to fit a later result.
> - **Evidence:** every table → a committed JSON in `results/` with its exact reproduce
>   command (`results/README.md`); key charts in `docs/figures/`.

*Caveats that qualify every "GO": single bull regime with one in-sample bear (2022, n≈259
days); EPS-surprise only (no revenue in the feed); survivorship in the 455-name list; small
short sample (~1.5k events); deployable capacity unmeasured (no volume/ADV feed).*

*Pricing convention: all sections 1-9 use SPLIT-ONLY prices (Polygon adjusted=true), so
returns EXCLUDE dividends -- long legs understated, shorts undercharged, partly netting in
dollar-neutral books; this may somewhat flatter the section-4 short-PEAD GO (short names'
yield vs SPY). Disclosure, not a recomputation -- see the 2026-07 dividend-treatment methods
addendum in the research log.*
