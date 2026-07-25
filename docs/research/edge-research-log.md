# Edge research log

The platform is a paper-first systematic-trading stack (pure-quant signals → rule-based
risk → human gate → broker → journal). This log is the permanent, tracked record of the
**edge-research** run on it: *does the trading logic have a real, deployable edge?* —
answered honestly, with a bias toward killing ideas rather than saving them.

## Methodology (the point — this is what makes the results trustworthy)

- **Pre-registration.** Pass/fail bars are module constants fixed *before* each run and
  never moved: **net Sharpe > 0.3 · profit factor > 1.05 · %positive windows > 60 · maxDD
  ≤ 25%** (stat-arb adds gross Sharpe > 0.5; the short book adds *must survive net of
  market*). Improving a strategy and re-testing against the **same** bars is legitimate;
  moving the bars after seeing results is not. Where a filter was outcome-motivated (§7),
  that is stated up front and a pre-committed stopping rule is applied.
- **Walk-forward, no look-ahead.** Rolling train (IS) → test (OOS); parameters are chosen
  on IS only and judged on the immediately-following OOS window they never saw; the OOS
  segments are stitched into one out-of-sample curve, which is the verdict. The IS↔OOS gap
  is the overfit signal. Leakage control is by **entry-date fold assignment + full-hold
  attribution**: each event belongs to exactly one fold by its entry date, OOS is strictly
  after IS, and a trade runs its full hold (P&L attributed to its entry fold) even if the
  exit spills past the window edge. *(This is not a formal purge/embargo gap — the folds
  are calendar-contiguous; the entry-date attribution is what prevents a trade from being
  scored in two folds.)* All prices are point-in-time (`get_closes_asof`).
- **No fabricated numbers.** Every signal/risk/return figure comes from pure code, not an
  LLM. When a data source is not in the connectors it is reported **"unavailable"** and the
  dependent diagnostic is skipped — never guessed. There is **no real borrow-rate,
  dollar-ADV/volume, or VIX feed**; anywhere those appear they are **labelled disclosed
  assumptions or proxies** (e.g. |EPS surprise| as a borrow-difficulty proxy, realized SPY
  vol as a VIX proxy), not data.
- **Net of costs.** Headline metrics are net of commission + slippage; shorts are also net
  of a disclosed borrow haircut and regime switches of a disclosed turnover cost.
- **Additive & offline.** Every experiment is a new `peadbt/` / `statarb/` module + a dev
  `scripts/` entrypoint + network-free tests; the live pipeline and scheduler are never
  touched, and no prior verdict/threshold is edited to fit a later result.

**Evidence trail.** Every number below traces to a committed JSON in
[`../results/`](../../results/) (see [`../results/README.md`](../../results/README.md) for the
source + exact reproduce command of each). Key figures are in
[`figures/`](figures/). A one-page executive version is
[`RESEARCH_SUMMARY.md`](RESEARCH_SUMMARY.md).

Universe for the broad tests: `data/statarb_universe.txt` (~455 current-ish US large-caps
→ survivorship bias, disclosed). Period 2022-01-01 → 2026-06-30 — **a predominantly bull
regime with one real bear leg (2022, S&P ~−19%)**, the recurring caveat behind every
verdict.

---

## 1. Pairs trading → **NO EDGE**

**Hypothesis.** Cointegrated stock pairs mean-revert: when the spread z-score is extreme,
short the rich leg / long the cheap leg and collect the reversion.

**Setup.** 20 hand-picked pairs, Engle-Granger cointegration + z-score entry/exit, with a
risk overlay (stop on z blow-out / cointegration break / max hold).

**Pre-registered thresholds** (walk-forward): net Sharpe > 0.3, PF > 1.05, %positive
windows > 60, maxDD ≤ 25%.

**Result.** (2022-07-01 → 2026-06-30)

| metric | Phase-0 backtest (with risk overlay) | walk-forward OOS |
|---|---|---|
| net return | −1.88% | −1.97% |
| net Sharpe | −0.52 | −0.87 |
| profit factor | 0.69 | 0.48 |
| max drawdown | −2.30% | −2.24% |

> **Source:** `results/pairs_backtest.json`, `results/pairs_walkforward.json` ·
> **Reproduce:** `python scripts/backtest_pairs.py --start 2022-07-01 --end 2026-06-30 --json bt_overlay.json`
> (the walk-forward JSON is from an earlier ad-hoc harness not in current `scripts/` — see `results/README.md`).

The committed backtest already includes the risk overlay and is still negative; the loss
concentrates in a **single pair** (NVDA/AMD) whose cointegration broke (the 2023–2025 AI
divergence), and `coint_break` exits whipsawed on ~2/3 of trades. Crucially the
walk-forward is negative **in-sample too** — so this is not overfitting, it is the absence
of an edge.

**Verdict: NO EDGE.** Root cause = pair *selection* (hand-picked, not point-in-time
re-selected); daily-liquid large-cap pairs no longer offer reliable reversion. Shelved.

**Caveats.** Tiny hand-picked universe; survivorship in the pair list; a single name
dominated the P&L (fragile by construction).

---

## 2. Stat-arb (PCA residual reversal) → **NO-GO**

**Hypothesis.** Remove market/sector factors via PCA; the residual (idiosyncratic) return
mean-reverts (Avellaneda–Lee style). Trade the residual s-score across a broad universe,
dollar-neutral.

**Setup.** ~455 names, daily PCA residualization + OU s-score, dollar-neutral book.
Pre-computed s-score panel per (lookback, n_factors); grid over s_open/s_close.

**Pre-registered thresholds** (walk-forward): gross Sharpe > 0.5, net Sharpe > 0.3,
PF > 1.05, %positive windows > 60, maxDD ≤ 15%.

**Result.**

| metric | Phase-0 backtest | walk-forward OOS |
|---|---|---|
| gross Sharpe | ~flat | **−0.72** |
| net Sharpe | −0.34 | −0.99 |
| net return | −4.50% | −13.90% |
| profit factor | 0.99 | 0.91 |
| %positive windows | — | 41.7% |
| max drawdown | −8.91% | −13.90% |

> **Source:** `results/statarb_backtest.json`, `results/statarb_walkforward.json` ·
> **Reproduce:** `python scripts/backtest_statarb.py --start 2022-07-01 --end 2026-06-30 --json statarb.json`
> and `python scripts/backtest_statarb_wf.py --start 2022-07-01 --end 2026-06-30 --json statarb_wf.json`

Phase-0 was already ~flat gross (PF 0.99). Walk-forward: IS-positive folds **collapsed
out-of-sample** (classic overfit) and even gross Sharpe was negative. Daily liquid
large-cap residual reversal has been arbitraged away.

**Verdict: NO-GO.** Shelved.

**Caveats.** Adjusted-close back-adjustment (post-date splits) is a known limitation;
survivorship; the edge, if any, would live in less-liquid names or faster horizons not
tradable on this stack.

---

## 3. PEAD long side (diversified WF) → **GO unhedged, but it's BULL BETA → NO-GO net of market**

**Hypothesis.** Post-Earnings Announcement Drift: after a high-quality EPS surprise a
stock keeps drifting in the surprise direction for days-to-weeks. Trade signed EPS
surprise = (actual − consensus)/|consensus|, honesty-gated (skip actual==0 placeholders,
|surprise| > 1.0 artifacts, missing estimate/actual).

**Setup.** Event-driven, point-in-time (no look-ahead): enter at the report-date close
(BeforeMarket) or next close (AfterMarket/unknown), hold N trading days, exit at close.
455 names, **diversified per-position sizing** (`--notional-pct 0.01`), walk-forward
train 252 / test 126 / step 126.

**Pre-registered thresholds:** net Sharpe > 0.3, PF > 1.05, %positive windows > 60,
maxDD ≤ 25% — **and the edge must survive net of market.**

**Result — unhedged (the pre-registered walk-forward):**

| metric | value |
|---|---|
| net Sharpe | **1.14** |
| profit factor | 1.42 |
| max drawdown | −8.30% |
| %positive windows | 85.7% (6/7) |
| net return | +42.3% |
| round-trips | 4,392 |
| reported beta vs SPY | −0.00 |
| **verdict** | **GO ✅** |

> **Source:** `results/pead_long_walkforward_diversified.json` ·
> **Reproduce:** `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_wide_diversified.json`

*(Sizing history: an uncapped fixed-notional book floated to ~15× gross and −79% maxDD
(NO-GO); a 1.5× hard gross cap fixed the DD but concentrated to ~15 names; the diversified
per-position delever above is the clean, validated book. Sources:
`results/pead_long_walkforward_uncapped.json`, `..._capped.json` — same script, add
`--max-gross-exposure 1.5` for the capped run, omit `--notional-pct` for the uncapped one.)*

**The catch — the reassuring beta ≈ 0 was a construction artifact.** The reported beta
came from `benchmark_comparison`, which **positionally zips two de-phased date series**
(business-day stitched dates vs. consecutive trading-day closes) — the misalignment
destroys the covariance and prints a spurious ≈ 0. Recomputing beta with **point-in-time
SPY aligned to each stitched date** gives the truth:

| market-exposure diagnostic (validated book) | value |
|---|---|
| **aligned beta vs SPY** | **+0.34** |
| mean book return on SPY-**up** days | +27.5 bps/day (hit 77%) |
| mean book return on SPY-**down** days | **−26.3 bps/day** (hit 21%) |
| mean book return in SPY-negative months | **−0.90%** |

The book plainly makes money when the market rises and loses when it falls — it is **net
long beta**, not market-neutral.

**Result — hedged (beta-1 SPY short = book net exposure), the net-of-market headline:**

| metric | unhedged | **hedged (β1 SPY)** |
|---|---|---|
| net Sharpe | +1.14 | **−0.56** |
| net return | +42.3% | **−14.9%** |
| %positive windows | 85.7% | 42.9% |
| max drawdown | −8.3% | −21.3% |
| beta vs SPY | +0.34 | −0.13 |
| **verdict** | GO ✅ | **NO-GO ❌** |

> **Source:** `results/pead_long_walkforward_hedged.json` (both the aligned-beta market split
> and the hedged verdict live in this one artifact) ·
> **Reproduce:** `python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --spy-hedge --json pead_wf_wide_hedged.json`

![PEAD long: hedging collapses the 'edge' — it was bull beta](figures/04_pead_long_hedged_collapse.png)

Hedging the market flips +42% into −15%; net Sharpe goes from +1.14 to −0.56. (The β1
hedge slightly over-shoots — hedged beta −0.13 — but interpolating to exact neutrality
lands net Sharpe ≈ −0.1, still a fail.)

**Verdict: the pre-registered GO stands as recorded, but it is BULL-MARKET BETA — it does
NOT survive net of market (NO-GO market-neutral).** Corroborated at the event level:
market-adjusted CAR for **long** (positive-surprise) names is **negative** (−0.60% at
hold 40, t ≈ −4.5) — after removing SPY, the "drift" reverses. The genuine idiosyncratic
drift is on the **short** side (see §4).

**Caveats.** Single bull regime; EPS-surprise only (the EODHD feed carries no revenue);
survivorship; EODHD `estimate` may be partially restated (mild look-ahead risk).

---

## 4. PEAD short side (market-neutral) → **GO** — the first deployable market-neutral edge

**Hypothesis.** The genuine idiosyncratic PEAD drift is on the SHORT side:
negative-surprise names underperform the market. Event-level market-adjusted CAR:

| hold | short market-adj CAR | t-stat | %positive | n |
|---|---|---|---|---|
| 40 | +1.35% | +4.98 | 58% | 1,558 |
| 60 | +1.48% | +4.38 | 58% | 1,556 |

> **Source:** `results/pead_market_adjusted_car.json` ·
> **Reproduce:** `python scripts/pead_market_adjusted.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --no-beta-adj --book-hold 10 --json pead_market_adjusted.json`

Test whether that short drift is a **deployable market-neutral edge**.

**Setup.** 455 names, diversified `--notional-pct 0.01`, walk-forward train 252 / test 126
/ step 126, fixed hold 40 (primary) and 60. Two constructions, both net of a disclosed
short-financing haircut (**50 bps/yr** on short notional):
1. short-only negative-surprise names + SPY hedge (isolate the short alpha);
2. dollar-neutral long/short ($½ long + $½ short — the longs drag).

**Pre-registered thresholds** (identical to §3): net Sharpe > 0.3, PF > 1.05, %positive
windows > 60, maxDD ≤ 25%, **and must survive net of market** (SPY-hedged / dollar-neutral
is the headline).

**Result — the headline is net of market AND net of borrow (1,174 short trades, 7 windows):**

| construction | net Sharpe | PF | maxDD | %pos | net return | beta | verdict |
|---|---|---|---|---|---|---|---|
| **short-only + SPY hedge, hold 40** | **1.32** | 1.26 | −5.7% | 85.7% | +27.2% | 0.14 | **GO ✅** |
| **short-only + SPY hedge, hold 60** | **1.27** | 1.23 | −6.0% | 100% | +35.9% | 0.20 | **GO ✅** |
| dollar-neutral, hold 40 | 1.35 | 1.35 | −5.2% | 85.7% | +33.2% | 0.02 | **GO ✅** |
| dollar-neutral, hold 60 | 0.53 | 1.11 | −5.2% | 85.7% | +11.7% | 0.05 | **GO ✅** |

> **Source:** `results/pead_short_walkforward.json` ·
> **Reproduce:** `python scripts/backtest_pead_short.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short.json`

**The key contrast with the long side.** In *raw* (market-exposed) terms the short-only
book LOSES — Sharpe −0.04 (hold 40) / −0.38 (hold 60), −2% to −17%, maxDD −20% to −28% —
because shorting loses in a bull market. But that raw loss is market beta (net-short beta
−0.38 / −0.59); **hedging it out REVEALS a strong positive alpha (Sharpe 1.3).** This is
the mirror image of §3: hedging *killed* the long book (its return was beta) and *reveals*
the short book (its beta was masking real alpha). All four pre-registered checks pass, and
it passes the survive-net-of-market bar by construction.

**Robustness / preference.** Short-only is stable across holds (1.32 → 1.27).
Dollar-neutral is best at hold 40 (1.35) but decays to 0.53 at hold 60 — because the long
leg's *negative* market-adj drift drags harder at longer holds (long market-adj CAR −0.60%
→ −0.76% from hold 40 → 60). So **short-only + SPY hedge is the cleaner, more robust
deployable form**; adding the longs helps only at the shorter hold and hurts at the longer.

**Verdict: GO (market-neutral).** The first deployable, market-neutral edge in the whole
program: negative-surprise post-earnings drift, shorted and market-hedged, ~1.3 net Sharpe
across hold 40/60, 6–7/7 positive windows, ~6% maxDD, net of a 50 bps borrow haircut.

**Caveats (do not oversell).**
- **Borrow/capacity is the real risk.** Modeled as a flat 50 bps — the drag at that rate is
  tiny (Sharpe 1.32 net vs. ~1.35 gross). But the names with the biggest negative surprises
  are exactly the ones prone to being **hard-to-borrow** (200–500+ bps, sometimes uncapped);
  real-world capacity and locate availability are NOT modeled and could materially erode
  this. This is the #1 thing to validate before any capital.
- **Single bull regime (2022–2026).** The short alpha is *revealed by hedging within a bull
  market*; it has not been tested in a bear/choppy regime. Encouraging but not conclusive.
- **Small sample** (~1.2k short trades) → wider error bars than the long side.
- EPS-surprise only; survivorship (current 455-name list); PF is daily-P&L based (the
  hedge/dollar-neutral overlays are not discrete round-trips); the §3 long-book WF verdict
  logic is untouched.

**Next.** Validate borrow/locate economics on the negative-surprise subset; test the
market-neutral short book in a down/choppy sub-period if data allows; consider ML
meta-labeling to rank which negative-surprise events drift hardest (raise PF / cut the
hard-to-borrow tail).

---

_Program summary: Pairs → NO EDGE · Stat-arb → NO-GO · PEAD long → GO-but-bull-beta
(NO-GO net of market) · **PEAD short (market-neutral) → GO**. The only survivor net of
market is the short-side, market-hedged PEAD book — borrow-robust (§5), capacity
unmeasured._

---

## 5. Borrow & capacity stress (of the §4 market-neutral short book)

**Concern.** §4's GO assumed a flat **50 bps** borrow. The names with the biggest negative
surprises are exactly the ones prone to being **hard-to-borrow** (200–500+ bps, sometimes
no locate), so a flat 50 bps is optimistic. Where does the edge break?

**No-fabrication discipline.** There is **no real borrow feed** — every bps below is a
DISCLOSED stress assumption, not data. There is **no volume feed** either → real
dollar-ADV (→ capacity) is genuinely **unavailable**. Borrow-difficulty proxy = **|EPS
surprise| magnitude** (STYLIZED: bigger negative surprise → assumed harder/costlier to
borrow). Bars unchanged; primary construction = short-only + SPY hedge, hold 40, 1,563
negative-surprise events (1,174 short trades).

**1 — Flat-haircut sweep (the headline).** The market-neutral net Sharpe barely erodes with
borrow; it **never reaches the 0.3 breakeven within 0–750 bps**:

| borrow bps | 0 | 50 | 100 | 200 | 300 | 500 | 750 |
|---|---|---|---|---|---|---|---|
| net Sharpe | 1.36 | 1.32 | 1.27 | 1.18 | 1.09 | 0.91 | **0.68** |
| PF | 1.27 | 1.26 | 1.25 | 1.23 | 1.21 | 1.17 | 1.12 |
| %positive | 85.7% | 85.7% | 85.7% | 85.7% | 85.7% | 71.4% | 71.4% |
| verdict | GO | GO | GO | GO | GO | GO | **GO** |

> **Source (all of §5 — sweep, tiered, HTB, buckets):** `results/pead_short_borrow_stress.json` ·
> **Reproduce:** `python scripts/backtest_pead_short_borrow.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_borrow.json`
> (borrow bps are disclosed stress assumptions; capacity is "unavailable — no ADV feed").

**Breakeven: none within the swept range** — even at an extreme **750 bps flat** (7.5%/yr),
net Sharpe is 0.68 (> 0.3), PF 1.12 (> 1.05), %pos 71% (> 60): still GO. (The drag is muted
because borrow accrues only on *live short notional*, which for the diversified 0.01-notional
book averages well under 100% of capital.)

**2 — Difficulty-tiered haircut** (stylized, disclosed: |surprise| pctile 50/75/90 →
50/150/300/500 bps). Net Sharpe **1.22**, PF 1.24, +25.2% → **GO**. Charging the hardest
names the most barely dents it (they are a small slice).

**3 — HTB exclusion** (drop the top-|surprise| quartile as un-shortable):

| subset | trades | net Sharpe | PF | net return | verdict |
|---|---|---|---|---|---|
| full | 1,174 | 1.32 | 1.26 | +27.2% | GO |
| **borrowable (bottom 75%)** | 887 | **1.26** | 1.26 | +20.6% | **GO** |
| excluded (top-25%, HTB) | 287 | 1.04 | 1.21 | +6.6% | GO |

**The borrowable subset survives on its own** (Sharpe 1.26); only **~24% of the dollar
alpha** came from the excluded hard-to-borrow tranche. The edge is **not** an artifact of
un-borrowable names.

**4 — Capacity: UNAVAILABLE.** No volume/ADV feed in the connectors → cannot cap short
notional at a % of ADV. Reported unavailable, **not fabricated.** This is now the #1
un-validated risk (deployable AUM is unknown even though borrow cost is survivable).

**5 — Extreme vs moderate |surprise| buckets** (pre-declared split at the 75th |surprise|
pctile = 0.157; extreme = 391 events, moderate = 1,172):

| bucket (net of market) | Sharpe @0 | Sharpe @300 | Sharpe @750 | ret @50 | verdict |
|---|---|---|---|---|---|
| EXTREME (top-25%, HTB/expensive) | 1.08 | 0.86 | 0.53 | +6.6% | GO |
| **MODERATE (bottom-75%, borrowable/cheap)** | **1.31** | 1.05 | 0.65 | **+20.6%** | **GO** |

The **moderate (borrowable) bucket carries the bulk of the alpha** (Sharpe 1.31 vs 1.08,
+20.6% vs +6.6%) and stays GO across the whole sweep. Consistent with §3: the edge is **not
concentrated in the expensive/un-borrowable names** — the deployable core is the
moderate-surprise, borrowable subset.

**Verdict: the market-neutral short edge is ROBUST to borrow.** It survives to ≥ 750 bps
flat, survives a tiered schedule, and survives dropping the hardest-to-borrow quartile
entirely (the borrowable subset alone is a Sharpe-1.26 GO carrying ~76% of the alpha). The
red-flag scenario (edge lives only in un-borrowable names) is **rejected**.

**The remaining gate is CAPACITY, not cost.** Borrow cost is survivable; deployable AUM is
unmeasured (no ADV feed) and, with a bull-only regime, is the key thing to validate before
capital — ideally with a real borrow/locate + ADV feed, and a bear/choppy sub-period test.

**Caveats.** Borrow rates are stylized assumptions, not a feed (treat breakevens as
sensitivity); single bull regime; |surprise| is a proxy for borrow difficulty, not a real
HTB list; capacity unmeasured; small extreme-bucket sample.

_Updated program summary: Pairs → NO EDGE · Stat-arb → NO-GO · PEAD long → bull beta
(NO-GO net of market) · **PEAD short (market-neutral) → GO, borrow-robust to ≥750 bps and
not reliant on un-borrowable names**; open risk = capacity (no ADV feed) + single regime._

---

## 6. Regime robustness (of the §4 market-neutral short book) → **RED FLAG: not regime-robust**

**Concern.** §4's GO was measured almost entirely in a bull: the walk-forward OOS begins
2022-12-21 (train 252 → the Jan–Oct 2022 bear leg, S&P ~−19% / Nasdaq ~−33%, sits in the
initial IS window and can never be an OOS day). So the question this closes: does the
hedged alpha HOLD OUTSIDE the bull, or was it merely *revealed by hedging within* a bull?

**Method (honest scope).** Because the WF OOS structurally excludes 2022, this conditions
the **FULL-PERIOD IN-SAMPLE** book — short-only + SPY hedge, hold 40, threshold 0 (both
pre-declared, nothing fitted → full-sample is not overfit; it is exactly what the
deployable strategy trades each day), 50 bps borrow. The §4 WF GO verdict is **untouched**;
this is a regime DIAGNOSTIC, not a re-verdict. Bars per bucket are a sanity check only —
small sub-samples, not moved goalposts. Vol is a labelled REALIZED-vol proxy (no VIX feed).

Including 2022 already drops the full-sample net Sharpe to **0.67** (vs §4's OOS 1.32) —
because the book **lost money in the bear**:

| bucket (hedged, net-of-market, net 50 bps) | n days | mean bps/d | net Sharpe | PF | verdict* |
|---|---|---|---|---|---|
| **CALENDAR — 2022 bear** | 259 | **−3.31** | **−1.58** | 0.76 | fail |
| CALENDAR — 2023-2026 bull | 912 | +2.84 | 1.28 | 1.26 | (sanity: pass-ish) |
| **SPY below 200-day MA** (downtrend) | 266 | **−1.42** | **−0.58** | 0.90 | fail |
| SPY above 200-day MA (uptrend) | 831 | +3.15 | 1.51 | 1.31 | pass |
| high realized-vol (proxy, median split @ 13% ann) | 586 | +0.85 | 0.37 | 1.07 | weak |
| low realized-vol | 585 | +2.11 | 1.00 | 1.20 | pass |
| SPY in drawdown (>10% off 252-peak) | 277 | +1.12 | 0.48 | 1.09 | weak |
| SPY normal | 894 | +1.59 | 0.74 | 1.14 | pass |

\* per-bucket sanity check vs the pre-registered bars; small samples — do not over-read.

> **Source:** `results/pead_short_regime_robustness.json` ·
> **Reproduce:** `python scripts/backtest_pead_short_regime.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_regime.json`
> (vol bucket uses a labelled realized-vol proxy — no VIX feed).

![PEAD short: hedged return by regime — bull-conditional](figures/06_pead_short_regime_buckets.png)

**The read is negative and must be stated plainly.** The hedged short "alpha" is **not
regime-agnostic**: it was **negative in the 2022 bear (Sharpe −1.58) and negative when SPY
is below its 200-day MA (Sharpe −0.58)** — i.e., it *lost money in the one real bear /
downtrend in the sample.* It is only marginally positive in the high-vol and drawdown
buckets (Sharpe 0.37 / 0.48), and those buckets are dominated by 2023–2026 stress episodes
(SVB Mar-2023, Aug-2024, 2025 selloffs) that behaved unlike the sustained 2022 bear. The
strong numbers live in the up-trend / low-vol / bull buckets.

**Economic reading (plausible).** In a sustained bear, beaten-down negative-surprise names
tend to be relatively resilient / squeeze (they have already de-rated), while the long-SPY
hedge falls — so the market-adjusted short drift **reverses sign**. That is exactly the
regime dependence the calendar + 200-MA splits show. It is economically sensible, not a
fluke.

**Verdict: NOT regime-robust — the §4 edge is substantially a BULL / UP-TREND phenomenon.**
The §4 walk-forward GO stands as recorded, but it was measured on an OOS window (2022-12
onward) that is almost entirely bull; the only real bear in the sample (2022) reverses the
edge to a loss. The earlier framing ("revealed by hedging within a bull") is the more
accurate one.

**Caveats (both directions).** This rests on a **single bear leg (2022, n=259 days)** — one
episode, not a distribution, so "the edge reverses in bears" is a strong flag but not a law.
Full-period in-sample (no OOS purity for the bear); realized-vol proxy, not VIX; sub-samples
small.

**Implication / next.** Do not treat the short PEAD book as a standalone market-neutral edge
for deployment as-is — it needs either (a) a trend/regime filter (e.g. stand down when SPY <
200-MA, where it bleeds), which would have to be validated OOS and pre-registered, or (b)
acceptance that it is a bull-conditional overlay, not an all-weather alpha. A second
independent bear (out-of-sample) is the real test and does not exist in this data.

_Final program summary (pre-§7): Pairs → NO EDGE · Stat-arb → NO-GO · PEAD long → bull beta
(NO-GO net of market) · PEAD short (market-neutral) → GO in the §4 bull-window OOS and
borrow-robust (§5), but **§6 shows it is NOT regime-robust.** §7 tests the one obvious
salvage (a 200-MA risk-off filter) and rejects it._

---

## 7. Regime filter (documented hypothesis) → **NO — salvage rejected, stop and pivot**

**Hypothesis (ONE pre-registered rule).** Stand down — go flat, no short, no hedge — when
SPY is below its N-day MA; otherwise hold the §6 book. Point-in-time MA (state at d−1
governs day d, no look-ahead); regime switches pay a disclosed 5 bps/side turnover cost.

**Honesty up front (this is the point).** The filter is **MOTIVATED by the single in-sample
2022 bear we already saw the book lose in** (§6). Improving the full-sample number by
removing exactly those days is **~in-sample by construction** — a documented hypothesis, not
validation. The N-day window is **PRE-DECLARED at 200**; 150 and 250 are reported only as an
**anti-cherry-pick check** and the best is **not** selected. It **cannot be OOS-validated
here** — the §4 WF OOS contains no bear, and there is only one in-sample bear.

**Pre-committed stopping rule (declared before results).** If NONE of 150/200/250 shows a
meaningful AND consistent Sharpe lift that is (a) not mostly explained by trading far less
and (b) not captured by a stand-aside control, then do NOT optimize/sweep further — declare
NO and pivot.

**Result** (full-period in-sample book; §6 unfiltered = Sharpe 0.67, maxDD −9.4%, +18.0%):

| N-day MA | filtered Sharpe | PF | maxDD | return | days removed | Sharpe on ACTIVE days | mask-on-SPY Sharpe |
|---|---|---|---|---|---|---|---|
| **200 (primary)** | **0.71** | 1.15 | −5.5% | +16.2% | 23% | 0.88 | 0.74 |
| 150 | 1.07 | 1.25 | −5.5% | +24.8% | 25% | 1.37 | 0.67 |
| 250 | 0.53 | 1.11 | −7.2% | +12.2% | 18% | 0.65 | 0.36 |

(passive buy-&-hold SPY Sharpe over the window = 0.64.)

> **Source:** `results/pead_short_regime_filter.json` ·
> **Reproduce:** `python scripts/backtest_pead_short_regime_filter.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --json pead_wf_short_regime_filter.json`

**Read — the salvage fails on every honesty axis:**
- **Not consistent / window-fragile.** The pre-declared primary **200-day barely moves
  (0.67 → 0.71, +0.04)**; **250-day makes it WORSE (0.53)**; only 150-day lifts it (1.07).
  A signal that only helps at one of three neighbouring windows — and not the pre-declared
  one — is window-luck, not a robust effect. Selecting 150 would be exactly the cherry-pick
  we forbade.
- **In-sample by construction.** The ~20–25% of days removed ARE the 2022-bear / below-200MA
  days §6 already flagged as losers. The drawdown improvement (−9.4% → −5.5%) is the trivial
  mechanical consequence of deleting known-bad days, not evidence of skill.
- **Not strategy-specific (stand-aside control).** The identical 200-MA mask lifts **passive
  long-SPY from 0.64 → 0.74 (+0.10)** — *more* than it lifts our market-neutral book (+0.04).
  The mask is generic risk-off market-timing; our book benefits **less** than a plain index
  would. So the effect is not a strategy-specific alpha.
- **Un-validatable.** Even the 150-day lift rests on one in-sample bear and cannot be
  confirmed out-of-sample in this data.

**Verdict: NO.** A generic 200-MA risk-off filter does **not** robustly lift the full-sample
number (primary window +0.04; 250-day negative), the lift where it appears is in-sample
day-removal captured as well or better by a stand-aside SPY control, and none of it can be
OOS-validated. **Per the pre-committed stopping rule we do not sweep or optimise further.**
The regime-filter salvage is rejected.

**Where this leaves the program.** No all-weather, deployable market-neutral edge has been
established. The short PEAD book is a **bull-conditional** phenomenon (§6) that a simple
regime filter does **not** rescue (§7). The disciplined move is to **pivot to a new
hypothesis**, not to keep tuning this one — e.g. a different signal family, a
cross-sectional (dollar-neutral within-sector) construction, or an event/catalyst type
with a plausible all-weather mechanism — each to be pre-registered and walk-forward tested
from scratch.

_Program summary (pre-§8): Pairs → NO EDGE · Stat-arb → NO-GO · PEAD long → bull beta (NO-GO
net of market) · PEAD short (market-neutral) → GO only in the bull-window OOS, borrow-robust
(§5) but **bull-conditional (§6) and not salvaged by a 200-MA risk-off filter (§7)**. Net
result of the program: **no validated all-weather edge**; the honest next step is a new
hypothesis, pre-registered and OOS-tested — not further tuning of the short book._

---

## 8. Betting-Against-Beta, H1 (sector-neutral, ex-ante beta-neutral) -> **NO-GO**

**Hypothesis** (pre-registered in `docs/hypothesis-proposals-2026-07.md` H1; thresholds
committed in `lowbeta/params.py` BEFORE any run). Leverage-constrained investors overpay
for high-beta stocks, leaving low-beta underpriced per unit of risk (Black 1972;
Frazzini-Pedersen 2014; within-industry per Asness-Frazzini-Pedersen 2014). Within each
sector: long the bottom beta bucket, short the top, legs scaled by 1/leg-beta to ex-ante
beta neutrality; gross 2.0x, per-name cap 2%, rebalance 21d, shorts charged 50 bps.
Honest counter-cite on record: Novy-Marx-Velikov (2022) -- net-of-cost BAB alpha in liquid
large caps is materially smaller; the memo's stated most-likely outcome was NO-GO.

**Data window registration.** Per the pre-registered rule in `lowbeta/params.py`, the
window is the longest span the Polygon plan serves, measured by
`scripts/probe_polygon_history.py` and committed BEFORE the first backtest. Probe result:
plan denied through 2021 (403 NOT_AUTHORIZED), earliest confirmed bar 2022-01-03 for all
probe names -> registered start **2022-01-01** (the program standard). No pre-2022 bear
legs are available on this plan; the single-2022-bear caveat therefore applies to this
test exactly as to every prior one.

**Setup.** 454 universe names + SPY (2 names excluded: sector unavailable, not guessed);
EODHD sector snapshot (disclosed: not point-in-time); walk-forward train 252 / embargo 5 /
test 126 / step 126 (first use of the formal purge/embargo from sec. 0 of the memo); grid
fixed at 4 combos (beta window {126, 252} x buckets {5, 3}); IS picks by net Sharpe, OOS
judges; costs per `backtest/costs.CostModel` + 50 bps borrow on live short notional.

**Pre-registered thresholds** (`lowbeta/params.py`, verbatim): stitched-OOS net
Sharpe > 0.3, PF > 1.05, %positive windows > 60, maxDD <= 15%, aligned |beta| < 0.15;
stress columns (300 bps borrow, 10 bps slippage) reported alongside; regime gate on the
full-period PRIMARY_COMBO book (2022 bear-leg net Sharpe >= 0 -> all-weather, [-0.5, 0)
-> conditional, < -0.5 -> NO-GO).

**Result** (7 OOS folds, 882 stitched OOS days, 2022-12-28 -> 2026-05-14; fold 7 skipped:
OOS block extends past the data end -- skipped, not fabricated):

| fold | OOS window | best (IS) | IS Sharpe | OOS Sharpe | OOS ret | aligned beta |
|---|---|---|---|---|---|---|
| 0 | 2022-12-28 -> 2023-06-21 | w126/b5 | 0.61 | -0.35 | -2.63% | -0.33 |
| 1 | 2023-06-22 -> 2023-12-14 | w126/b5 | 0.50 | -0.48 | -2.50% | -0.26 |
| 2 | 2023-12-15 -> 2024-06-07 | w252/b5 | -0.28 | -0.39 | -2.24% | -0.45 |
| 3 | 2024-06-10 -> 2024-12-02 | w252/b3 | -0.57 | +1.39 | +6.29% | -0.32 |
| 4 | 2024-12-03 -> 2025-05-27 | w126/b5 | 0.71 | +0.03 | -0.22% | -0.12 |
| 5 | 2025-05-28 -> 2025-11-19 | w252/b5 | 1.18 | -1.68 | -11.55% | -0.46 |
| 6 | 2025-11-20 -> 2026-05-14 | w252/b5 | -0.69 | -1.94 | -13.00% | -0.51 |

| pre-registered check | actual | bar | pass? |
|---|---|---|---|
| OOS net Sharpe | **-0.59** | > 0.3 | FAIL |
| OOS profit factor | 0.90 | > 1.05 | FAIL |
| %positive OOS windows | 14.3% (1/7) | > 60 | FAIL |
| max drawdown (net) | **-32.0%** | <= 15% | FAIL |
| aligned beta vs SPY | **-0.28** | abs < 0.15 | FAIL |

Stitched OOS net return **-24.79%**, Sortino -0.80. Stress columns (same per-fold combos,
never re-selected): 300 bps borrow -> net Sharpe **-0.72**; 10 bps slippage -> **-0.63**
(stress cannot rescue a fail; reported per the pre-declared table). Param stability across
folds: beta_window 126 picked 3x / 252 picked 4x; quintiles picked 6x / terciles 1x --
no stable IS preference, and IS-best was itself negative in 3 of 7 folds.

Regime gate (full-period book, PRIMARY_COMBO w252/b5, nothing fitted): 2022 bear-leg
(2022-01-03 -> 2022-10-14, n=205 days) net Sharpe **+0.69** -> the gate label alone would
read "all-weather". It is moot: the gate is an additional bar, not a substitute -- the
full-period book itself has net Sharpe -0.55 and aligned beta -0.24, i.e. the book made
money in the bear the same way it lost money in the bull: residual short-market exposure.

> **Source:** `results/lowbeta_bab_walkforward.json` (window registration:
> `results/polygon_history_probe.json`) |
> **Reproduce:** `python scripts/probe_polygon_history.py --json results/polygon_history_probe.json`
> then `python scripts/backtest_lowbeta_wf.py --start 2022-01-01 --end 2026-06-30 --json lowbeta_wf.json`

**Read -- why it failed (both pre-named failure modes, the secondary one dominant):**
- **The ex-ante beta neutrality failed ex-post, persistently and in one direction.** Every
  fold's aligned beta is negative (-0.12 to -0.51) despite the 1/leg-beta scaling: shrunk
  trailing betas systematically under-estimated the realized beta gap between the high- and
  low-beta buckets, leaving the book net short the market through a mega-cap-led rally.
  This is verbatim the memo's stated secondary failure mode ("ex-ante beta neutrality
  failing ex-post in a mega-cap-led rally... leaving the book effectively short-market
  precisely when SPY rips -- this is measurable and the |beta| gate will catch it"). The
  gate caught it. The worst bleeds (folds 5-6: -11.6%, -13.0%) coincide with the strongest
  beta violations (-0.46, -0.51).
- **No underlying alpha visible either.** Per-fold gross Sharpe is negative alongside net
  (e.g. fold 0: -0.28 gross vs -0.35 net), IS-best Sharpe was negative in 3 of 7 folds, and
  there is no IS->OOS persistence (IS 1.18 -> OOS -1.68 in fold 5). Consistent with the
  memo's primary failure mode (Novy-Marx-Velikov: liquid large-cap BAB crowded to ~0) --
  though with the beta leak this large, the two cannot be cleanly decomposed from this one
  pre-registered run, and the stopping rule forbids the extra runs that would decompose
  them. The pre-declared anti-cherry-pick diagnostics (same book without sector neutrality
  / without beta scaling) were controls against a false GO and are moot on a NO-GO.
- **The +0.69 bear-leg Sharpe is not an all-weather signal.** A book that is short-market
  by leak profits in a bear mechanically. Reading it as regime robustness would repeat the
  sec. 3 mistake in mirror image (there: bull beta dressed as alpha; here: bear "robustness"
  that is just short beta).

**Verdict: NO-GO.** All five pre-registered bars fail; per the pre-committed stopping rule
in `lowbeta/params.py`, the one pre-declared stress table is reported above and the verdict
stands -- no sweeps, no new windows, no re-runs, no beta-scaling salvage (re-fitting the
neutralization after seeing it fail would be exactly the sec. 7 anti-pattern).

**Caveats.** Single 2022 bear (probe confirms no deeper history on this plan); sector
snapshot not point-in-time (disclosed; GICS changes are rare); survivorship in the 455-name
list; 4.5y window is short for a monthly-horizon factor; costs/borrow per the platform's
disclosed models, no real borrow feed.

**Where this leaves the program.** H1 joins the kill list with a clean, fully
pre-registered NO-GO -- the first hypothesis in the program where the window itself was
registered by a committed probe before any run. The failure is informative: the
constraint-based low-beta premium, in THIS universe (liquid US large caps, 2022-2026,
mega-cap-led), is either crowded away or un-harvestable without a beta-neutralization
method better than shrunk trailing betas -- and validating such a method would be a new
pre-registered hypothesis, not a patch. Per the July 2026 memo ranking, the next candidate
is **H2 (sector- and market-residualized idiosyncratic momentum)**, to be run against the
same registered 2022-01-01 window and the same common gates.

_Program summary (pre-sec. 9): Pairs -> NO EDGE | Stat-arb -> NO-GO | PEAD long -> bull beta
(NO-GO net of market) | PEAD short (market-neutral) -> GO only in the bull-window OOS,
borrow-robust (sec. 5) but bull-conditional (sec. 6), salvage rejected (sec. 7) | **BAB H1 ->
NO-GO (sec. 8): all five bars fail, the ex-ante beta hedge leaked -0.28 short-market, and no
gross alpha was visible underneath.** Still no validated all-weather edge; next up is the
pre-registered H2 (residual momentum) on the same registered window._

---

## 9. Idiosyncratic (residual) momentum, H2 (sector-neutral, dollar-neutral) -> **NO-GO**

**Hypothesis** (pre-registered in `docs/hypothesis-proposals-2026-07.md` H2; thresholds
committed in `resmom/params.py` BEFORE any run). Investors underreact to firm-specific
information; momentum on market- and sector-residualized returns keeps the underreaction
drift while stripping the factor exposure that causes raw-momentum crashes
(Blitz-Huij-Martens 2011; Grundy-Martin 2001; Gutierrez-Pirinsky 2007). Signal: 252d OLS
of each name on SPY + an ex-self equal-weight same-sector index; score = sum of formation-
window residuals / their std. Formation 12-2 (skip the most recent month) or 6-1; within
each sector LONG the top bucket / SHORT the bottom; equal-weight, DOLLAR-NEUTRAL legs
(deliberately no beta scaling this time), gross 2.0, per-name cap 2%, rebalance 21d,
shorts charged 50 bps. Window: the registered 2022-01-01 start
(`results/polygon_history_probe.json`), unchanged.

**A structural bias caught BEFORE registration (the sec. 8 lesson applied).** The naive
"sum the OLS residuals" construction is mechanically broken here: with an intercept
subtracted, full-window residuals sum to ~0, and because the 12-2 formation block spans
231 of the 252 regression days, the score collapses to MINUS the skipped month -- a
short-term reversal signal (the family sec. 2 already killed), silently wearing a momentum
label. The registered construction therefore follows Blitz-Huij-Martens exactly: betas are
fit WITH an intercept, but the residual KEEPS the alpha (e = r - b_mkt*mkt - b_sec*sec).
Declared in `resmom/params.py` and `resmom/signal.py` before the first run, with a
known-answer test pinning it.

**Pre-registered thresholds** (`resmom/params.py`, verbatim): stitched-OOS net
Sharpe > 0.3, PF > 1.05, %positive windows > 60, maxDD <= 15%, aligned |beta| < 0.15,
PLUS the momentum-crash tripwire: worst single OOS calendar month > -8%. Stress columns
(300 bps borrow, 10 bps slippage) reported alongside; regime gate on the full-period
PRIMARY combo (12-2, quintile) book, same bounds as H1. Construction-bias diagnostics
(REPORTED, never selected on): (a) the same OOS blocks on RAW momentum; (b) the per-fold
aligned-beta table with a constant-sign flag.

**Result** (7 OOS folds, 882 stitched OOS days, 2022-12-28 -> 2026-05-14; fold 7 skipped:
OOS block extends past the data end -- skipped, not fabricated):

| fold | OOS window | best (IS) | IS Sharpe | OOS Sharpe | OOS ret | aligned beta |
|---|---|---|---|---|---|---|
| 0 | 2022-12-28 -> 2023-06-21 | 12-2/b5 | 1.53 | -1.30 | -10.21% | -0.50 |
| 1 | 2023-06-22 -> 2023-12-14 | 6-1/b3 | 0.20 | +0.46 | +1.72% | +0.05 |
| 2 | 2023-12-15 -> 2024-06-07 | 6-1/b3 | 0.04 | -0.69 | -3.32% | -0.16 |
| 3 | 2024-06-10 -> 2024-12-02 | 12-2/b5 | 0.64 | +0.36 | +1.71% | -0.07 |
| 4 | 2024-12-03 -> 2025-05-27 | 12-2/b3 | 0.40 | +0.91 | +4.19% | -0.06 |
| 5 | 2025-05-28 -> 2025-11-19 | 12-2/b5 | 0.80 | +0.68 | +4.63% | -0.40 |
| 6 | 2025-11-20 -> 2026-05-14 | 6-1/b5 | 0.64 | +1.46 | +10.68% | +0.35 |

| pre-registered check | actual | bar | pass? |
|---|---|---|---|
| OOS net Sharpe | **0.23** | > 0.3 | FAIL |
| OOS profit factor | **1.03** | > 1.05 | FAIL |
| %positive OOS windows | 71.4% (5/7) | > 60 | pass |
| max drawdown (net) | **-17.4%** | <= 15% | FAIL |
| aligned beta vs SPY | -0.13 | abs < 0.15 | pass |
| worst OOS month (crash tripwire) | -5.61% | > -8% | pass |

Stitched OOS net return +7.59%, Sortino 0.31. Stress columns (same per-fold combos, never
re-selected): 300 bps borrow -> net Sharpe **0.03**; 10 bps slippage -> **0.17** (the thin
edge has no cost headroom). Param stability: formation 12-2 picked 4x / 6-1 picked 3x,
quintile 4x / tercile 3x -- no stable IS preference, and fold 0 is a textbook IS->OOS
collapse (IS 1.53 -> OOS -1.30).

Regime gate (full-period book, PRIMARY combo 12-2/b5, nothing fitted): 2022 bear-leg
(2022-01-03 -> 2022-10-14, n=205 days) net Sharpe **+0.92** -> gate label "all-weather";
full-period net Sharpe 0.64, full-period aligned beta -0.12. Unlike H1 this is NOT a
short-beta leak in disguise (see diagnostic (b)) -- the full-period, fixed-parameter book
was genuinely profitable, including in the bear. The gate is an additional bar, not a
substitute: the OOS verdict is what counts, and it fails.

Construction-bias diagnostics (pre-declared, reported, never selected on):
- **(a) RAW momentum control: raw slightly BEATS residual** -- same OOS blocks, same
  12-2/b5 book on raw returns: net Sharpe 0.26 vs the residual book's 0.23 (return +9.58%
  vs +7.59%). Per the pre-declared reading, this is a thesis kill in itself: if
  residualization does not beat raw, the claimed mechanism ("the alpha lives in the
  residual") is unsupported in this sample -- even had the bars passed, the GO would have
  been suspect. (Both books fail the bars; the raw book also has the worse crash month,
  -7.31% vs -5.61%, which is the one thing residualization visibly improved.)
- **(b) Per-fold aligned beta: mixed signs (-0.50, +0.05, -0.16, -0.07, -0.06, -0.40,
  +0.35), constant-sign flag False.** No H1-style one-directional leak; the two large
  negative-beta folds (0 and 5) are transient loadings, not a construction bias.

> **Source:** `results/resmom_walkforward.json` (window registration:
> `results/polygon_history_probe.json`) |
> **Reproduce:** `python scripts/backtest_resmom_wf.py --start 2022-01-01 --end 2026-06-30 --json resmom_wf.json`

**Read -- why it failed (the memo's own predicted failure mode, statistical power, plus a
thesis miss):**
- **The point estimate is positive but everywhere below the bars.** +7.6% over 882 OOS
  days, 5/7 positive windows, Sharpe 0.23, PF 1.03: "indistinguishable from zero," which
  the H2 memo itself pre-named as the most likely outcome and which program discipline
  scores as NO-GO. No cost headroom: 300 bps borrow flattens it to 0.03.
- **The drawdown bar failed on the pre-named episode.** Fold 0 (OOS starting 2022-12-28)
  lost -10.2% with beta -0.50: the Jan-2023 loser/junk rally the memo explicitly flagged
  ("one sharp reversal episode (Jan-2023-style loser rally sits inside the OOS) can
  dominate the verdict"). The stitched maxDD of -17.4% vs the 15% bound traces to that
  single episode plus fold 2.
- **The residualization thesis did not earn its keep.** The raw control matching/beating
  the residual book says whatever weak momentum exists in this universe/period is NOT
  specifically idiosyncratic -- the sector/market stripping mostly removed signal along
  with exposure (it did soften the crash month, its one visible benefit).
- **What is genuinely encouraging (and insufficient).** The full-period fixed-parameter
  book was positive in the 2022 bear (+0.92) with mixed-sign fold betas -- the all-weather
  MECHANISM claim was not refuted the way H1's was. The failure is size, not sign: the
  edge, if any, is too thin for the bars and for costs.

**Verdict: NO-GO.** Three of six pre-registered bars fail; per the pre-committed stopping
rule in `resmom/params.py`, the pre-declared stress and diagnostic tables are reported
above and the verdict stands -- no sweeps, no new windows, no re-runs, no formation-window
tuning.

**Caveats.** Single 2022 bear; ~4.5y is severely power-limited for a monthly-horizon
factor (the memo's stated primary failure mode -- a true Sharpe-0.5 process would fail
these bars often by luck alone; this result cannot distinguish "no edge" from "edge too
small to prove here"); sector snapshot not point-in-time; survivorship in the 455-name
list; no real borrow feed.

**Where this leaves the program.** Both July-2026 committee hypotheses are now honestly
dead on this stack: H1 (BAB) failed on construction leak + absent alpha, H2 (residual
momentum) failed on effect size + a thesis-diagnostic miss. That completes the committee's
stated purpose for the pair ("even two NO-GOs meaningfully narrow where any edge on this
stack could still live"): in liquid US large caps, 2022-2026, with closes + a sector
snapshot, neither a constraint-based risk premium nor a residualized behavioral drift
clears deployable bars net of costs. The remaining directions all need something the
platform does not have today: more history (a second bear), point-in-time fundamentals,
or intraday/volume data (`get_bars_asof` is still the highest-value additive
infrastructure). The honest next step is a data-capability decision, not another
hypothesis on the same closes.

_Final program summary: Pairs -> NO EDGE | Stat-arb -> NO-GO | PEAD long -> bull beta
(NO-GO net of market) | PEAD short (market-neutral) -> GO only in the bull-window OOS,
borrow-robust (sec. 5) but bull-conditional (sec. 6), salvage rejected (sec. 7) | BAB H1 ->
NO-GO (sec. 8) | **residual momentum H2 -> NO-GO (sec. 9): positive but sub-bar (Sharpe
0.23, PF 1.03, maxDD 17.4%), no cost headroom, and the raw-momentum control matched the
residual book, leaving the idiosyncratic-drift thesis unsupported.** Program total: six
families tested, zero validated all-weather edges; next decision is data capability, not
another closes-only hypothesis._

---

## Methods addendum 2026-07: dividend treatment

**Status: ADDITIVE disclosure appended after the fact. It does NOT edit or
re-run any section 1-9 verdict; it records a pricing-convention caveat that
applies uniformly to all of them, and fixes the convention going forward.**

Context: the EOD price entitlement purchased in July 2026 revealed that EODHD's
default `adjusted_close` is TOTAL-RETURN (splits + dividends) while Polygon's
`adjusted=true` -- the price source for every backtest in sections 1-9 -- is
SPLIT-ONLY (splits only, dividends NOT added back). The EODHD-vs-Polygon trust
gate confirmed the convention exactly: the total_return run diverged on 40/45
names by the cumulated dividend, and the like-for-like split_only run matched
every dividend payer to 0.000000
(`results/eodhd_vs_polygon_validation_splitonly.json`).

**(a) What every section 1-9 result actually used.** All prior results are on
SPLIT-ONLY prices: reported returns EXCLUDE dividends. A dividend payer's ex-div
price drop is booked as a negative price return with no offsetting dividend
credit. This is a uniform property of the whole program, disclosed here
retroactively; it is not a defect specific to any one section.

**(b) Direction of the bias.** LONG a dividend payer: return UNDERSTATED by its
dividend yield (the price return is booked, the dividend is not received).
SHORT a dividend payer: return OVERSTATED -- the book takes the ex-div price
drop as a gain but is never charged the dividend the short actually owes the
lender (undercharged). In a DOLLAR-NEUTRAL book the two effects partially net;
the residual bias is the dividend-yield SPREAD between the long and short legs,
not the gross yield.

**(c) The section-4 short-PEAD GO specifically.** That book is short
negative-surprise names and long SPY as the hedge. Split-only pricing FLATTERS
it on both legs: the short leg is not charged its names' dividends (overstated),
and the long-SPY hedge does not receive SPY's ~1.5pct dividend (understated) --
net, the book keeps the short names' dividends and forgoes SPY's, so the
omitted-dividend tailwind is roughly yield(short names) - yield(SPY).
Beaten-down (negative-surprise) names often carry an above-market yield, so the
section-4 GO -- the program's only survivor net of market -- may be somewhat
FLATTERED by omitted dividend accounting. This is a DISCLOSURE, not a
recomputation: the section-4 verdict stands as recorded, with this added
caveat. Magnitude is not estimated here (that book used no dividend feed), but a
~1-3pct/yr leg-yield spread over 2022-2026 is the plausible order.

**(d) Convention ruling going forward.**
- REPLICATIONS of an existing section 1-9 hypothesis on a longer EODHD window
  stay SPLIT-ONLY, so the ONLY variable versus the original is the window;
  total-return is reported as a PRE-DECLARED SECONDARY column, never selected on.
- ALL FUTURE NEW hypotheses register TOTAL-RETURN as the PRIMARY convention (it
  is what an investor actually earns, and it charges the short its dividends),
  with split-only as a secondary cross-check.
- The `BACKTEST_PRICE_ADJUSTMENT` setting (split_only | total_return, default
  split_only) makes the convention an explicit, cache-namespaced switch so the
  two can never be silently mixed within a run.

> **Evidence:** `results/eodhd_vs_polygon_validation.json` (total_return, FAIL
> by dividend) and `results/eodhd_vs_polygon_validation_splitonly.json`
> (split_only: dividend payers match to 0.000000; the residual flags are a
> Polygon 2023-05-30 bad print and the DHR Veralto-spinoff convention, both
> recorded under known_anomalies, third-reference confirmed).

**(e) Spinoff treatment (added 2026-07-03, ruling R2).** EODHD's `/splits`
back-adjustment treats spinoffs as split-like events (the distributed entity's
value is removed from the parent's adjusted price); this convention is ADOPTED
as economically correct, no per-name exclusions. Disclosure, uniform and NOT
recomputed: prior Polygon-priced results (sections 1-9) embed phantom spinoff
losses on affected names -- under Polygon split-only a spinoff distribution
shows as an uncompensated price drop booked as a loss with no offsetting
distribution credit (e.g. DHR->Veralto 2023-10-02: Polygon -13.85% vs EODHD
-2.82% on the ex-date). None are enumerated retroactively; this is a disclosure
only, and the sections 1-9 verdicts stand as recorded.

---

## 10. PEAD-short REPLICATION on EODHD split_only, 2015-2021 unseen (2026-07-03) -> **NO-GO**

**What this is.** A pre-registered replication (`results/replication_registration_2026-07.json`,
committed BEFORE any run) of the section-4 market-neutral short-PEAD book on EODHD
split_only pricing (trust gate `..._splitonly.json` FAIL disposed under ruling R1;
split_only adopted, spinoff convention R2). Same pre-registered bars, unchanged
(`peadbt/walkforward.py`: net Sharpe > 0.3, PF > 1.05, %pos > 60, maxDD <= 25%; headline
= SPY-hedged MARKET-NEUTRAL; hold 40 primary, hold 60 reported; borrow 50 bps; 455-name
current universe; WF train 252 / test 126 / step 126). The ONLY variable vs section 4 is
the WINDOW. **PRIMARY = 2015-01-01..2021-12-31 (strictly unseen -- section 4 was run
2022-2026); SECONDARY = 2015-01-01..2026-06-30 (diagnostic only, R4).** Earnings audited
to 2014 (`results/eodhd_earnings_depth_audit.json`). One run per window, stopping rule in
force.

**Fetch note (integrity).** peadbt marks each open position every day
(`get_closes_asof(ticker, day, 5)`), which needs ~1e6 distinct point-in-time pulls
(~2.16M split_only API calls) -- infeasible under the daily API cap. Prices were served
by an ADDITIVE full-history warmer (`connectors/eodhd_local_history.py`): one full EOD +
/splits fetch per name (~910 calls), then every as-of slice reproduced LOCALLY through
the provider's own point-in-time split math. Verified byte-identical to live fetching
across NVDA/AAPL 4:1 splits, VTR/JCI spinoffs and SPY; each regime run self-checks that
the reconstructed market-neutral Sharpe equals the run's saved value (matched to 1e-12).
No prices were changed; only where the raw bars come from.

**Result (headline = market-neutral, hold 40; hold 60 = also-reported diagnostic).**

| window | hold | market-neutral net Sharpe | PF | %pos | maxDD | beta | verdict |
|---|---|---|---|---|---|---|---|
| **PRIMARY 2015-2021** | 40 | **-0.05** | 0.98 | 41.7% | -14.2% | 0.05 | **NO-GO** |
| PRIMARY 2015-2021 | 60 | 0.20 | 1.04 | 66.7% | -14.5% | 0.06 | NO-GO |
| SECONDARY 2015-2026 | 40 | 0.30 | 1.06 | 52.4% | -16.8% | 0.07 | NO-GO |
| SECONDARY 2015-2026 | 60 | **0.41** | 1.08 | 76.2% | -15.4% | 0.09 | **GO** (diagnostic only) |

Dollar-neutral long/short is NO-GO in every cell (the long leg's negative market-adjusted
drift drags: primary hold-40 -0.08, secondary hold-40 -0.04). 1769 short trades (primary)
/ 3294 (secondary); a few names with no pre-listing history (DOW, FOXA, HWM, IR; BF.B /
BRK.B absent on EODHD `.B`) were excluded, reported not guessed.

**Regime buckets (R4; FRONT AND CENTER -- market-neutral hold-40 stitched OOS,
`analytics/regime_buckets.py`).**

| window | SPY<200dMA net Sharpe (n) | all-weather gate | 2018Q4 leg (n=61) | 2020 crash leg (n=24, LOW-N) |
|---|---|---|---|---|
| PRIMARY | **-0.15** (n=210) | **NOT all-weather** | -1.38 | +2.12 |
| SECONDARY | **-0.49** (n=515); SPY>200dMA **+0.58** | **NOT all-weather** | -1.38 | +2.12 |

Same buckets for the hold-60 also-reported book (the one cell that prints a GO, in the
secondary): more regime-balanced than hold-40 but the GO cell still fails the gate.

| window (hold 60) | SPY<200dMA net Sharpe (n) | all-weather gate | SPY>200dMA | 2018Q4 (n=61) | 2020 crash (n=24, LOW-N) |
|---|---|---|---|---|---|
| PRIMARY | +0.51 (n=210) | all-weather (label) | +0.12 | -0.96 | +1.87 |
| SECONDARY | **-0.01** (n=515) | **NOT all-weather** | +0.56 | -0.96 | +1.87 |

At hold 60 the PRIMARY book satisfies the all-weather label (+0.51) yet is still NO-GO on
the bars (Sharpe 0.20 < 0.30); the SECONDARY hold-60 GO cell (0.41) FAILS the gate (-0.01,
flat on bear-trend days). So the single GO in this replication is neither the headline hold
nor all-weather. (`results/regime_buckets_pead_short_{primary,secondary}_hold60.json`.)

**Read.** On strictly unseen 2015-2021 data the market-neutral short book is a NO-GO on
the headline hold (Sharpe -0.05, below every bar). The secondary full-window hold-60 cell
prints a GO (0.41) -- but per R4 a SECONDARY diagnostic never upgrades a PRIMARY failure,
and it is a non-headline hold. Decisively, the R4 regime gate FAILS in both windows: the
book is NEGATIVE on SPY-below-200dMA days (-0.15 primary, -0.49 secondary) and positive
only in up-trends (SPY>200dMA +0.58 secondary). That is exactly the section-6 RED FLAG
reproduced on a second, longer, unseen sample: **bull-conditional, not regime-robust.**
The lone positive regime cell is the LOW-N 2020 crash leg (+2.12, n=24), which R4
pre-committed to never treat as a sole basis -- and it must not be here.

**Verdict: NO-GO.** Primary headline fails the bars; the all-weather regime gate fails in
both windows. Per the stopping rule the pre-declared tables above are reported and the
verdict stands -- no sweeps, no re-runs. This does not edit the section-4 verdict; it
tests the same book on unseen data and finds the bull-conditionality confirmed.

> **Source:** `results/pead_short_primary_2015_2021.json`,
> `results/pead_short_secondary_2015_2026.json`,
> `results/regime_buckets_pead_short_{primary,secondary}.json` |
> **Registration:** `results/replication_registration_2026-07.json` |
> **Reproduce:** `BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/run_prefetched.py scripts/backtest_pead_short.py --start 2015-01-01 --end 2021-12-31 --universe-file data/statarb_universe.txt --json results/pead_short_primary_2015_2021.json`

---

## 11. Residual momentum H2 REPLICATION on EODHD split_only, 2015-2021 unseen (2026-07-03) -> **NO-GO**

**What this is.** Pre-registered replication of the section-9 H2 book (sector- and
market-residualized momentum, dollar-neutral) on EODHD split_only, same windows and same
unchanged bars (`resmom/params.py`: net Sharpe > 0.3, PF > 1.05, %pos > 60, maxDD <= 15%,
aligned |beta| < 0.15, worst OOS month > -8%; PRIMARY_COMBO 12-2/quintile; borrow 50 bps,
300 bps stress; slippage 10 bps stress; sector map = today's GICS snapshot, disclosed).
The only variable vs section 9 is the window. Same prices/warmer/integrity checks as
section 10.

**Result (stitched OOS).**

| window | net Sharpe | PF | %pos | maxDD | aligned beta | worst month | raw-vs-residual | verdict |
|---|---|---|---|---|---|---|---|---|
| **PRIMARY 2015-2021** | **-0.27** | 0.94 | 50.0% | -32.1% | -0.11 (pass) | -10.5% (fail) | **raw BEATS residual** (-0.20 vs -0.27) | **NO-GO** |
| SECONDARY 2015-2026 | -0.10 | 0.97 | 42.9% | -38.8% | -0.14 (pass) | -16.1% (fail) | residual >= raw (-0.10 vs -0.16) | NO-GO |

Only aligned-beta passes; 5 of 6 bars fail in each window. Stress: primary 300 bps borrow
-> -0.45, 10 bps slippage -> -0.33; secondary -> -0.30 / -0.16. The pre-registered 2022
bear-leg regime gate is not-evaluable in the primary window (no 2022 days) and prints
-0.94 -> NO-GO in the secondary. Per-fold aligned beta is mixed-sign in both (constant-sign
flag False -- no H1-style one-directional leak).

**Regime buckets (R4).**

| window | SPY<200dMA net Sharpe (n) | all-weather gate | 2018Q4 leg (n=61) | 2020 crash leg (n=24, LOW-N) |
|---|---|---|---|---|
| PRIMARY | +1.37 (n=204) | all-weather (label) | +1.40 | +3.77 |
| SECONDARY | +0.60 (n=495) | all-weather (label) | +1.28 | **-2.41** (sign FLIP) |

**Read.** On unseen 2015-2021 data residual momentum is a clear NO-GO (Sharpe -0.27,
worse than the marginal +0.23 of the section-9 2022-2026 run), and the raw-momentum
control BEATS the residual book in the primary -- the idiosyncratic-drift thesis is not
merely unproven here, it is contradicted on the unseen sample. Note the nuance the R4
buckets expose: resmom is genuinely COUNTER-CYCLICAL -- it makes money on SPY-below-200dMA
days (+1.37 / +0.60) and LOSES in up-trends (SPY>200dMA -0.54 / -0.24), so the R4
all-weather GATE label is satisfied. But the gate is an ADDITIONAL bar, never a substitute:
the deployable OOS bars fail decisively, so the verdict is NO-GO. The low-n 2020 crash leg
FLIPS sign between windows (+3.77 -> -2.41) -- a textbook demonstration of why R4
pre-committed to never rest a conclusion on it.

**Verdict: NO-GO.** Both windows fail the bars; the raw-vs-residual control kills the
thesis on the primary. Pre-declared tables reported, verdict stands.

> **Source:** `results/resmom_primary_2015_2021.json`,
> `results/resmom_secondary_2015_2026.json`,
> `results/regime_buckets_resmom_{primary,secondary}.json` |
> **Registration:** `results/replication_registration_2026-07.json` |
> **Reproduce:** `BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/run_prefetched.py scripts/backtest_resmom_wf.py --start 2015-01-01 --end 2021-12-31 --universe-file data/statarb_universe.txt --sector-file data/lowbeta_sectors.json --json results/resmom_primary_2015_2021.json`

**Program note.** Both July-2026 replications on strictly unseen 2015-2021 data are NO-GO
and worse than their original 2022-2026 runs: PEAD-short's edge is confirmed
bull-conditional (fails the SPY-below-200dMA gate in both windows), and residual
momentum's idiosyncratic thesis is contradicted by its own raw control. The unseen window
did not rescue either edge; it weakened both.

---

## 12. Survivorship-delta experiment (PEAD-short on the PIT universe, 2026-07-03) -> **IMMATERIAL -- survivorship is not the lever**

**What this is.** The pre-registered decisive first test on the survivorship-free PIT universe
(`docs/survivorship-delta-experiment-2026-07.md`; program family test #9 under the DSR rule,
N=9). The section-4/10 PEAD-short book is run UNCHANGED, gated through the PIT-membership
arm (an event is tradeable iff the name is in the snapshot effective for its date;
`pituniverse/membership.py`). Two arms isolate survivorship: **Arm S** = PIT tier1, delisted
INCLUDED (survivorship-free); **Arm B** = the SAME tier1 ranking with the delisted names
REMOVED (survivor-only control; Arm B is a strict subset of Arm S, so the delta is exactly
the effect of the delisted names). Headline = market-neutral, hold 40. Windows R4 (PRIMARY
2015-2021 unseen; SECONDARY 2015-2026 diagnostic). EODHD split_only pricing.

**Result (headline hold-40 market-neutral net Sharpe).**

| window | Arm S (surv-free) | Arm B (surv-only) | dS = S - B | maxDD S / B |
|---|---|---|---|---|
| **PRIMARY 2015-2021** | **0.039** (NO-GO) | **0.107** (NO-GO) | **-0.068** | 13.5% / 12.0% |
| SECONDARY 2015-2026 | 0.218 (NO-GO) | 0.511 (GO) | -0.293 | 29.8% / 12.0% |

Hold-60 (reported): primary S 0.387 / B 0.502 (dS -0.115); secondary S 0.284 / B 0.590.

**Read.** On the governing PRIMARY window the survivorship delta is `dS = -0.068`
(`|dS| < 0.3`, no verdict sign-flip -- both NO-GO) -> **IMMATERIAL** by the pre-registered
rule. The direction is the OPPOSITE of the hypothesis: the survivorship-free arm is
consistently WORSE (dS < 0 in every cell). The survivorship-channel instrumentation explains
why -- the delisted names ADD gross short P&L (+22.9% primary / +31.3% secondary of short
P&L, on 322/2020 and 405/3688 short trips) but add far more TAIL RISK: Arm S maxDD blows out
(secondary 29.8% vs 12.0%). Shorting the eventually-delisted "worst names" mixes bankruptcies
(profit) with acquisitions at a premium (blow-ups) -> net positive raw return, net negative
RISK-ADJUSTED. Bull-conditionality persists: Arm S fails the R4 SPY-below-200dMA gate on the
primary (-0.250, not all-weather), reproducing sections 6/10 on the survivorship-free
universe. The SECONDARY Arm B GO (0.511) is a survivor-BIASED result on the diagnostic window
-- exactly the flattered GO the experiment warns against -- and never upgrades the primary.

**Guardrail note.** The delisted short P&L (positive gross) leans on the exit-at-last-close
handling (conservative on collapses) and is NOT net of realistic distressed borrow, so Arm S's
added return is if anything OPTIMISTIC; the robust takeaway is the lower risk-adjusted Sharpe.

**Verdict: IMMATERIAL -- survivorship / breadth is NOT the lever for PEAD-short.** The
large-cap null generalizes to the survivorship-free, broader-liquidity universe. Per the
pre-registered decision rule the program DEPRIORITIZES universe expansion for this book. No
deployment GO (headline NO-GO in both primary arms), so DSR is not triggered; any GO-looking
cell (hold-60 primary, or the biased secondary) would still have to clear DSR >= 0.95 at N=9.
This is the cheap, decisive negative the experiment was designed to produce -- it steers the
program away from a PIT short-side program that would not have paid off.

> **Source:** `results/pit_pead_short_{S,B}_{primary,secondary}.json` |
> **Registration:** `docs/survivorship-delta-experiment-2026-07.md`,
> `results/test_ledger.json` (family test #9) |
> **Reproduce:** `BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/run_prefetched.py scripts/backtest_pead_short_pit.py --arm S --window primary --start 2015-01-01 --end 2021-12-31 --json results/pit_pead_short_S_primary.json`

---

## 13. C1 defensive low-volatility (H1b) on the PIT universe, total-return, 2015-2026 -> **NO-GO -- short-beta in disguise (the pre-registered failure mode, confirmed)**

**What this is.** The first PIT-universe HYPOTHESIS (2nd committee memo C1,
`docs/hypothesis-proposals-2026-07b.md`; program family test #10, DSR N=10). Defensive
low-vol cross-section (`lowvol/`, pre-registered `lowvol/params.py`): within each sector, LONG
lowest / SHORT highest TOTAL realized volatility, DOLLAR-neutral, **no beta scaling** (the
section-8 fix), `|aligned beta| < 0.15` RETAINED as a GATE. Episode-keyed PIT tier1+2 (3,342
names), TOTAL-RETURN pricing, WF 252/embargo5/126/126, 4-combo grid, per-window regime gate,
DSR >= 0.95 for a GO. One run.

**Data-correctness fix (registration rule: both values recorded).** The first run's aggregate
was corrupted by a total-return `adjusted_close` UNDERFLOW -- a handful of names (e.g. KBL)
whose adjusted close alternates ~0.001 vs a ~217 median; sizing at 0.001 buys ~1e9 shares and
blows up on the next mark (fold 10: OOSret -20,557%, beta 200.57; stitched net +3.8e12%). Fixed
in `statarb/data_panel.py`: a non-positive price, or a print < 1% / > 100x the name's OWN
median, is a corrupt underflow -> MISSING (NaN). Data-integrity, not a strategy knob; a no-op
for split-only raw closes (sections 1-12 unchanged); not look-ahead. Pre-fix (glitched) run
preserved at `results/lowvol_wf_pre_fix_glitched.json`; the verdict is NO-GO under BOTH (the
beta gate fails regardless).

**Result (clean run; headline total-vol / dollar-neutral).**

| stitched-OOS bar | actual | bar | pass? |
|---|---|---|---|
| OOS net Sharpe | **0.15** | > 0.3 | FAIL |
| OOS profit factor | **0.83** | > 1.05 | FAIL |
| %positive OOS windows | 23.8% (5/21) | > 60 | FAIL |
| max drawdown (net) | **-94.6%** | <= 15% | FAIL |
| aligned beta vs SPY | **-0.53** | abs < 0.15 | FAIL |
| DSR (Bailey-Lopez de Prado) | **0.00** | >= 0.95 (N=10) | FAIL |

Net cumulative -93%; stress borrow-300bps 0.12 / slippage-10bps 0.14 (no headroom). Regime
gate: **SPY-below-200dMA net Sharpe +0.57 (all-weather PASS)**; legs Q4-2018 -0.05, 2022 bear
+0.55, 2020-crash -8.91 (LOW-N, never a sole basis). Diagnostics (REPORTED, never selected):
idio-vol sort net Sharpe 0.09 (beta -0.25); no-sector 0.20 (beta -0.70); beta-scaled section-8
comparison 0.12 (beta -0.24) with **per-fold aligned beta negative in every fold and
constant-sign = TRUE -- the section-8 leak signature**.

**Read.** The pre-registered #1 failure mode is exactly what happened: **a dollar-neutral
long-low-vol / short-high-vol book is structurally SHORT-BETA** (aligned beta -0.53, negative
every fold), so the retained `|beta| < 0.15` gate fails decisively. The defensive thesis is
NOT wrong -- the book IS counter-cyclical (positive on SPY-below-200dMA days, all-weather gate
passes) -- but it earns that by being short-market, not market-neutral, so it is a short-beta
tilt, not a deployable market-neutral defensive edge. It also fails on return (Sharpe 0.15, PF
0.83, 24% positive windows, -94.6% drawdown) and DSR (0.00 at N=10). Every construction variant
(idio-vol, no-sector, beta-scaled) is negative-beta and sub-bar; there is no market-neutral
low-vol edge in this universe.

**Verdict: NO-GO.** Five of five bars fail plus DSR; per the pre-committed stopping rule the
pre-declared stress/diagnostic tables are reported and the verdict stands -- no sweeps, no new
windows. C1 answers its open question cleanly: a defensive sort in this universe cannot be made
market-neutral by dollar-neutral construction -- it is short-beta, the same wall section 8 hit,
now confirmed to be intrinsic to the sort, not the beta-scaling.

> **Source:** `results/lowvol_wf.json` (clean), `results/lowvol_wf_pre_fix_glitched.json`
> (pre-fix) | **Registration:** `docs/hypothesis-proposals-2026-07b.md`, `lowvol/params.py`,
> `results/test_ledger.json` (family test #10) |
> **Reproduce:** `BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return venv/bin/python scripts/backtest_lowvol_wf.py --start 2015-01-01 --end 2026-06-30 --json results/lowvol_wf.json`

**Addendum (2026-07-03) -- consistency under the panel-validation layer.** The committed
`results/lowvol_wf.json` (net Sharpe **+0.15**) was produced under the interim NaN-print
underflow fix, which KEPT corrupt-data names (their bad prints masked to NaN). The subsequent
permanent panel-validation layer (`statarb/panel_validation.py`) instead EXCLUDES a name whose
series fails a physical-bounds check. Re-running C1 unchanged under that layer therefore drops
the corrupt names entirely and yields net Sharpe **-0.90** (sibling artifact
`results/lowvol_wf_post_validation_layer.json`) -- so `Reproduce` above now returns -0.90, not
+0.15. **The finding is UNCHANGED under both pipelines: verdict NO-GO, aligned beta ~-0.5
(short-beta every fold), 5/5 bars + DSR fail.** The two artifacts bracket the same conclusion;
the committed `lowvol_wf.json` is left untouched as the as-recorded family-test #10 result, and
the sibling documents the post-layer reproduction.

The layer was then FROZEN with a raw cross-consistency refinement (`statarb/panel_validation.py`,
for C2): an off-median extreme is excluded only if the RAW close is inconsistent on those dates
(non-positive, off its own raw median, or an absurd adj/raw factor); a raw-corroborated extreme
is KEPT as `extreme_but_consistent`. On the C1 universe the frozen layer excludes 194 names (was
212) and keeps 18 (e.g. AMC, EXPR, FTR, GEVO -- genuinely low real prices), and C1 still
reproduces to net Sharpe -0.90 (NO-GO, beta -0.50) -- the finding is stable across the whole
data-quality treatment.

> **Sibling:** `results/lowvol_wf_post_validation_layer.json` (frozen layer; net Sharpe -0.90,
> beta -0.50, NO-GO) | **Reproduce (post-layer):** same command with `--json results/lowvol_wf_post_validation_layer.json`

---

## 14. C2 small/mid-cap PEAD (tier2/3) under a realistic ADV cost model -> **NO-GO -- the drift is real GROSS but does not survive costs (Chordia et al. confirmed)**

**What this is.** Program family test #11 (2nd committee memo C2, `peadmc/params.py`; DSR N=11).
The first adversarial cost test the platform can pose now that volume data exists: NOT "is there
PEAD drift" (there is) but **"does any construction survive a realistic, ADV-participation
-capped cost model in the illiquid tail where the drift is strongest?"** Honest counter-cite and
crux: Chordia, Goyal, Sadka, Sadka & Shivakumar (2009) -- PEAD is concentrated in the most
illiquid names and is largely eliminated by realistic costs. Episode-keyed PIT tier2/3 (6,258
names -> 83,863 PIT-gated events), TOTAL-RETURN, WF 252/embargo5/126/126, entry-date attribution.
HEADLINE = hedged-long (long positive-surprise + beta-1 SPY short); the ADV model
(`half_spread{t1 5,t2 15,t3 40 bps} + k*sqrt(participation)`, p_max 10% of trailing-21d ADV$) is
what the bars judge NET of. Grid hold{40,60} x threshold{0,0.05}.

**Two data-integrity corrections (both recorded).** (i) The event engine marks per-event, so it
BYPASSES build_panel -- the frozen validation layer (sec. 13) was not applied and the first run's
magnitudes were corrupted by the total-return underflow glitch (~6.5% of tier2/3 names, e.g.
ACOR/ABTC/AHP). Fixed by validating each traded name's total-return series vs its raw close and
EXCLUDING 376 corrupt-price names (`results/peadmc_excluded_names.json`). (ii) The original
registration omitted a gross cap (mirroring peadbt's uncapped default); on ~80k events that gave
~8x unintended leverage (~820 concurrent 1% positions), so magnitudes were a leverage artifact.
Director-approved AMENDMENT: `MAX_GROSS_EXPOSURE = 1.0` (fully invested; was uncapped/None),
first-come headroom sizing. Neither moves a verdict bar; the NO-GO holds under every version
(pre-fix `results/peadmc_wf_pre_validation_glitched.json`, uncapped
`results/peadmc_wf_pre_grosscap.json`, final `results/peadmc_wf.json`).

**Result (clean; hedged-long headline, NET of the ADV model).**

| stitched-OOS bar | actual | bar | pass? |
|---|---|---|---|
| OOS net Sharpe | **0.14** | > 0.3 | FAIL |
| OOS profit factor | **1.01** | > 1.05 | FAIL |
| %positive OOS windows | 38.1% (8/21) | > 60 | FAIL |
| max drawdown (net) | **-41.4%** | <= 15% | FAIL |
| aligned beta vs SPY | **-0.01** | abs < 0.15 | PASS (hedge works) |
| DSR (N=11) | **0.00** | >= 0.95 | FAIL |

**GROSS-of-cost alongside: Sharpe 0.30, +41.4%. GROSS-TO-NET GAP: Sharpe 0.16 / return
-30.9% -- THE FINDING.** 2x-cost stress net Sharpe **-0.01** (dies). Participation cap **0/5,448
fills bind (0%)** -- at $100k the 10%-ADV cap never binds, so COSTS not capacity are the killer at
this size (capacity would bind at scale, disclosed). Regime: SPY-below-200dMA **+0.26
(all-weather PASS)**; legs Q4-2018 -1.40, 2020-crash -1.29 (LOW-N), 2022 bear +1.08. Secondaries
(reported, never headline): dollar-neutral Sharpe 0.28, short-hedged Sharpe 0.00 (borrow
UNMODELLED). Coverage: 0.50-0.78 events per listed name-quarter per year.

**Read.** The tier2/3 PEAD drift is GENUINE gross-of-cost (Sharpe 0.30, +41%, and the hedge is
clean at beta -0.01) -- but the realistic ADV cost model roughly HALVES it to net Sharpe 0.14 /
+10%, below the 0.3 bar, with only 38% of OOS windows positive; doubling costs turns it negative.
This is exactly the Chordia et al. prediction, now measured on our data: **the drift is real but
not capturable after realistic costs -- the gross-to-net gap IS the answer.** The all-weather
regime gate passes, but the net edge is sub-bar, so it is not deployable.

**Verdict: NO-GO.** Four of five bars fail plus DSR; per the pre-committed stopping rule the
pre-declared stress/secondary/coverage tables are reported and the verdict stands -- no sweeps.
C2 answers its adversarial question cleanly: **no tier2/3 PEAD construction survives the ADV cost
model.** Program state: 11 completed family tests, zero all-weather deployable survivors.

> **Source:** `results/peadmc_wf.json` (final), `results/peadmc_wf_pre_grosscap.json`,
> `results/peadmc_wf_pre_validation_glitched.json` | **Registration:**
> `docs/hypothesis-proposals-2026-07b.md`, `peadmc/params.py`, `results/test_ledger.json`
> (family test #11, MAX_GROSS_EXPOSURE amendment recorded) |
> **Reproduce:** `BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return venv/bin/python scripts/run_prefetched.py scripts/backtest_peadmc_wf.py --start 2015-01-01 --end 2026-06-30 --json results/peadmc_wf.json`

## 15. Q1 gross-profitability quality cross-section (Novy-Marx 2013) on the PIT universe, total-return, 2015-2026 -> **REGISTERED 2026-07-07 (result PENDING)**

**Registration only (this section).** Bars were frozen in `qualfactor/params.py` and the trial
ledger incremented to `n_registered = 12` / `N = 12` BEFORE the first backtest run, per the
research house law. The result and verdict will be appended to THIS section after the single
pre-registered run; no prior section is edited.

**Hypothesis (fixed).** Novy-Marx (2013): gross profitability predicts the cross-section of
returns. Per name, point-in-time,
`GP = (total_revenue - cost_of_revenue) / total_assets`, sourced from `fundpanel.as_of(ticker,
date)` so each value is lagged to its filing_date (look-ahead-free). LONG the top quintile (high
GP), SHORT the bottom quintile (low GP).

**Committed design (see `qualfactor/params.py`).**
- **Universe/window:** episode-keyed PIT tier1+2, survivorship-free, `2015-01-01..2026-06-30`.
  The window is bounded by pituniverse membership depth (45 quarterly snapshots from 2015-06-30);
  a name contributes ONLY while it is a real member at that date, so no post-delisting phantom
  quarter (e.g. the probe's BBBY quarters dated after delisting) can enter. **2000 and 2008 are
  out of the PIT-universe range and are reported as unavailable -- never fabricated.**
- **Data hygiene (from the depth probe):** GP is computed by us; the provider `gross_profit` is
  never read. A name is rankable only if its as-of quarter has `total_revenue`,
  `cost_of_revenue` and `total_assets` all present with `cost_of_revenue > 0` and
  `total_assets > 0` -- this drops the older quarters where COGS is null and the provider's
  `gross_profit == revenue` fallback would fabricate `GP == revenue/assets`. Unavailable ->
  dropped, never imputed. Missing-filing_date quarters use the labelled `period_end + 90d` proxy
  (`fundamentals_reporting_lag_days`, is_proxy flag); the headline includes them (conservative
  lag, no look-ahead), and a real-filing-date-only variant is a reported diagnostic.
- **Portfolio:** dollar-neutral + SECTOR-neutral (EODHD GICS), long top / short bottom quintile,
  monthly rebalance, `GROSS_TARGET = 1.0`, `PER_NAME_CAP = 0.02`, NO beta scaling (avoids the
  section-8 leak). `|aligned beta| < 0.15` is a PASS/FAIL gate, not a target; beta is recomputed
  PIT-correctly (point-in-time SPY on identical panel rows -- finding #1).
- **Costs:** net of 5 bps/side slippage + 50 bps flat borrow on the short leg; gross AND net
  reported; 10 bps slippage and 300 bps borrow are pre-declared stress columns.
- **Walk-forward:** IS(252) -> embargo(5) -> OOS(126), step 126. The factor is fixed, so IS tunes
  nothing; OOS judges. Entry-date/full-hold attribution so no trade is scored twice.

**Pre-registered bars (do not move).** net Sharpe > 0.3 - PF > 1.05 - %positive windows > 60 -
maxDD <= 15% - `|aligned beta|` < 0.15 (net of costs) - **DSR >= 0.95 at N=12**. Also reported:
all-weather behavior across the drawdowns the window spans (q4_2018, crash_2020 [LOW-N], bear_2022;
SPY<200dMA regime leg). **Stopping rule:** on any bar FAIL, report the pre-declared tables and
STOP -- no sweeps, no re-runs, no bar-moving.

> **Registration:** `qualfactor/params.py`, `results/test_ledger.json` (family test #12, N=12) |
> **Reproduce (result, once run):** `python scripts/run_qualfactor.py --json results/qualfactor_gp_result.json`

### Q1 RESULT (2026-07-07) -> **NO-GO** (5/5 headline bars PASS, DSR fails)

Single pre-registered run, exactly as frozen. Universe: PIT tier1+2 = 3342 names (3153 with
usable quarterly fundamentals after hygiene); 21 OOS walk-forward windows, 2646 stitched OOS
days; total-return pricing. `results/qualfactor_gp_result.json`.

**Stitched OOS verdict vs the frozen bars:**

| bar | actual | threshold | pass |
|---|---|---|---|
| net Sharpe | **0.46** | > 0.3 | PASS |
| profit factor | **1.08** | > 1.05 | PASS |
| % positive windows | **81.0%** | > 60 | PASS |
| max drawdown (net) | **11.6%** | <= 15% | PASS |
| \|aligned beta vs SPY\| | **0.04** | < 0.15 | PASS |
| **DSR (N=12)** | **0.028** | >= 0.95 | **FAIL** |

**Verdict: NO-GO.** This is the FIRST book in the program to clear all five headline bars, and
it does so honestly: the aligned PIT beta is -0.04 and is small with MIXED sign across folds
(+0.04 .. -0.24), i.e. a genuinely market-neutral book -- NOT the constant-negative short-beta
leak that sank sections 8 and 13. It is also all-weather on the legs the window spans: SPY-below
-200dMA net Sharpe **+1.23** (n=458), q4_2018 **+5.11**, bear_2022 **+0.97** (crash_2020 -2.55 is
LOW-N, n=24, never a sole basis). 2000 and 2008 are OUT OF the pituniverse range (membership
starts 2015-06-30) and are reported as unavailable, never fabricated.

**Why it still fails: the Deflated Sharpe Ratio.** DSR = **0.028** << 0.95. The per-observation
Sharpe is only 0.029 (0.46 annual), and the daily return distribution is heavily NON-normal --
skew **-1.40**, kurtosis **19.97** (crash-prone left tail). Against the N=12 expected-maximum
-Sharpe benchmark (this is the 12th pre-registered family), the probability the true Sharpe
exceeds the selection-bias hurdle is 3%. A modest, fat-tailed, negatively-skewed edge as the 12th
trial is exactly what the anti-p-hacking rule is designed to reject -- so it does.

**Pre-declared stress / diagnostics (reported, never selected on):**
- Borrow 300 bps stress: net Sharpe **0.20** (drops below the 0.3 bar under a heavier borrow).
- Slippage 10 bps stress: net Sharpe **0.41** (survives the cost bar).
- Real-filing-date-only (exclude the 90d proxy rows): **0.47** -- the proxy is not inflating the
  headline (0.46).
- No-sector-neutral: **0.43** -- sector-neutrality is not the driver.

**Stopping rule honored.** One bar (DSR) fails, so the pre-declared tables above are reported and
the verdict STANDS. No sweeps, no new windows, no re-runs, no bar-moving. Program state: **12
completed family tests, still zero all-weather DSR-clearing survivors** -- though Q1 is the
closest yet on the headline bars, and its clean market-neutrality + all-weather profile make it
the most interesting near-miss. The binding constraint is the deflated-Sharpe distribution
penalty, not a market-beta leak.

> **Source:** `results/qualfactor_gp_result.json` | **Registration:** `qualfactor/params.py`,
> `results/test_ledger.json` (family test #12, N=12) |
> **Reproduce:** `python scripts/run_qualfactor.py --json results/qualfactor_gp_result.json`

## Exploratory addendum 2026-07-16: Cash-Based Operating Profitability (CbOP) + raw-OP robustness -> **CbOP dead on EODHD; profitability cross-section DECAYED post-2020** (OFF-LEDGER)

> **NOT a registered trial.** This is an EXPLORATORY, off-ledger study. It created no frozen
> `params.py`, did **not** touch `results/test_ledger.json`, and did **not** increment the
> trial count (still **12 completed family tests**; the next registration slot is N=13). No
> DSR gate, no GO/NO-GO decision. `qualfactor/` stayed byte-identical throughout. The purpose
> was to decide -- cheaply, before spending on Sharadar -- whether a new profitability angle
> was worth a powered, registered test. It is not.

**Motivation.** With gross profitability (Q1, section 15) the closest prior near-miss (5/5 headline
bars pass, DSR **0.028** fails at **N=12**), we asked a 1T-parameter model (Kimi) for
mechanistically-distinct hypotheses. Its top pick was **Cash-Based Operating Profitability**
(CbOP; Ball, Gerakos, Linnainmaa & Nikolaev 2016) -- operating profitability stripped of
working-capital accruals, claimed to *subsume* both the profitability and the accruals
anomalies. We built a new additive exploratory harness `cashprof/` (preflight -> signal ->
portfolio/engine/folds -> run -> robustness gate), reusing `fundpanel`/`pituniverse`/
`backtest`/`statarb`/`analytics` and a **read-only import** of the frozen
`qualfactor.gross_profitability` for the GP comparator.

**Preflight-first coverage gate.** EODHD's fundamentals entitlement is fine (163 quarters back
to 1985, delisted included). Over **108,505** name-quarters (2015+), CbOP is computable on
**81.8%**. Core current working-capital items are well covered -- net receivables **93.1%**,
inventory **81.0%**, accounts payable **95.9%** -- but three current components are
**structurally absent in EODHD (always null): prepaid_expenses, deferred_revenue_current,
accrued_expenses**; deferred-revenue-long-term is only ~50% covered. So we could only test a
**3-component "core CbOP"** (a documented deviation from Ball et al.'s full current-WC
definition), zero-filling the changes of the absent components.
`results/cashprof_coverage_preflight_full_clean.json` -- reproduce:
`python scripts/cashprof_coverage_preflight.py --json results/cashprof_coverage_preflight.json`.

**FINDING 1 -- CbOP-on-EODHD = NO (the accrual adjustment DESTROYED the signal).** Phase-2
study over 2015+ (`results/cashprof_exploratory_2015plus.json`): dollar- + sector-neutral
quintile long/short, quarterly, PIT-lagged, aligned beta on identical rows, 34 walk-forward
quarters. Core CbOP net Sharpe **-0.09** (aligned |beta| 0.03); **raw OP net Sharpe +0.52**
(|beta| 0.01); GP +0.19. CbOP-vs-OP daily-return corr **0.62**, CbOP-vs-GP **0.66** (distinct,
but dead). Stripping accruals took the strongest thing in the study (raw OP 0.52) DOWN to -0.09
-- the **reverse** of Ball et al. -- most likely because the reduced 3-component EODHD version
injects noise rather than cleaning it. Reproduce:
`python scripts/run_cashprof.py --json results/cashprof_exploratory_2015plus.json`.

**FINDING 2 (decisive) -- the profitability cross-section has DECAYED post-2020.** Raw
operating profitability (OP = Revenue - COGS - SGA + R&D, deflated by average assets) was the
strongest thing in the study, so we ran a **pre-declared, off-ledger robustness gate**
(`results/cashprof_op_robustness_2015plus.json`) that partitions the phase-2 **daily** OOS
long-short return rows by fold `test_end` into sub-period A (test_end <= 2020-12-31),
sub-period B (test_end >= 2021-01-01), and the 2022 bear (subset of B) -- a reconciliation
guard proves the full-sample recap equals the phase-2 numbers within 1e-10. Raw OP's entire
edge is in **2015-2020** and **decays to zero in 2021-2026**, and the same decay is **systemic
across every profitability variant**:

| variant | full 2015+ Sharpe | sub-A (<=2020) Sharpe | sub-B (>=2021) Sharpe | 2022 net return | \|2022 maxDD\| |
|---|---|---|---|---|---|
| raw OP | +0.52 | **+1.58** | **+0.04** | +2.3% | 3.2% |
| GP | +0.19 | +1.28 | -0.33 | +4.3% | 2.4% |
| core CbOP | -0.09 | +0.76 | -0.46 | +5.0% | 2.1% |

(Daily obs: A n=784 / 12 folds, B n=1433 / 22 folds, 2022 n=260. Raw-OP aligned |beta| A 0.03,
B 0.003 -- clean market-neutral in both.) The mechanical ">0 in both halves" criterion
technically passed for raw OP (0.04 > 0), but read honestly, **sub-period B is economically
nil** and every profitability book flips or fades post-2020 (crowding / post-publication
decay). Reproduce: `python scripts/run_op_robustness.py --phase2
results/cashprof_exploratory_2015plus.json --json results/cashprof_op_robustness_2015plus.json`.

**Decisions.**
1. **CbOP-on-EODHD = NO** -- distinct from OP/GP but dead; the 3-component EODHD reduction
   cannot reproduce Ball et al.'s cleaning.
2. **Raw OP is NOT a live lead** -- its full-sample 0.52 was carried entirely by 2015-2020 and
   is dead in the most recent, most decision-relevant OOS (2021-2026).
3. **Do NOT spend on Sharadar for OP / profitability** -- a longer historical test would likely
   confirm a premium that is already dead live, the worst kind of false positive.
4. This **corroborates the standing conclusion** that the daily US-equity profitability
   cross-section is harvested at our scale; the honest next step is a different data
   class/structure, not another profitability angle.
5. A DRAFT unregistered pre-registration doc for a powered OP test exists
   (`docs/research/op-powered-test-DRAFT-prereg.md`) but we are **NOT pursuing it** given the
   decay.
6. The **live GP paper forward-test runs in exactly this decayed regime** -- temper
   expectations; this month's small gain is noise.

**Lesson recorded.** The pre-declared robustness floor was too lenient (">0" rather than a
meaningful net-Sharpe floor, e.g. > 0.3): a 0.04 sub-period Sharpe "passed" a criterion that
should have flagged it. Future off-ledger gates should pre-commit an economically meaningful
floor, not a sign test. Separately, the **preflight-first + robustness-gate discipline again
prevented wasted spend** -- it caught that CbOP was infeasible-to-distinct on EODHD and that
raw OP's headline number was a single-sub-period artifact, before any Sharadar budget.

> **Sources:** `results/cashprof_coverage_preflight_full_clean.json`,
> `results/cashprof_exploratory_2015plus.json`, `results/cashprof_op_robustness_2015plus.json`
> (all marked `"exploratory": true, "registered": false`). **Harness:** `cashprof/` +
> `scripts/{cashprof_coverage_preflight,run_cashprof,run_op_robustness}.py`. **Ledger:**
> untouched (N stays 12). This addendum edits no prior section.

## Exploratory addendum 2026-07-17: investment (asset-growth/CMA) factor -> **NO standalone; profitability and investment are COUNTER-CYCLICAL regime bets, not all-weather edges** (OFF-LEDGER)

> **NOT a registered trial.** EXPLORATORY, off-ledger. No frozen `params.py`, no
> `results/test_ledger.json` change, trial count unchanged (**12 completed family tests**;
> next slot N=13). No DSR gate, no GO/NO-GO. `qualfactor/` byte-identical. This addendum
> edits no prior section.

**Motivation.** The 2026-07-16 study found the profitability cross-section (OP/GP/CbOP) strong
2015-2020 and decayed post-2020. Investment / asset growth (Cooper-Gulen-Schill 2008 / FF5 CMA
/ Hou-Xue-Zhang) is a **different, value-adjacent dimension**; we asked (a) does it have a
standalone edge on 2015+, and (b) since it is distinct from profitability, does it survive the
same 2015-20 vs 2021-26 decay -- reusing the exact `cashprof` engine/folds/costs/neutralization
and robustness machinery (additive; existing scorers/engine untouched).

**FINDING A -- investment standalone = NO.** Signal: `Investment = (TA_t - TA_{t-4}) / TA_{t-4}`
(YoY asset growth), winsorized 1/99; **pre-declared direction LONG low-growth (conservative) /
SHORT high-growth (aggressive) = FF5 CMA** (fixed in code so the sign cannot be flipped).
`total_assets` YoY coverage **99.2%** (49,420 name-quarters). Full-sample net Sharpe **-0.35**,
aligned |beta| 0.074, maxDD 0.28 -- not alive standalone. It **IS a genuinely distinct
dimension** from profitability: corr(investment, raw OP) = **-0.29**, corr(investment, GP) =
**+0.04** (low, and negative vs OP). Descriptive robustness criteria **NOT met on two counts**:
sub-period A Sharpe -1.80 (fails ">0 in both halves") **and** sub-period B aligned |beta| 0.136
> 0.10 (fails "|beta| < 0.10 in both"). `results/cashprof_investment_2015plus.json` +
`results/cashprof_investment_robustness_2015plus.json`; reproduce:
`python scripts/run_cashprof_investment.py --json results/cashprof_investment_2015plus.json
--robustness-json results/cashprof_investment_robustness_2015plus.json`.

**FINDING B (decisive) -- profitability and investment are COUNTER-CYCLICAL.** The two families
move in opposite regimes (corr -0.29), and the sub-period cut makes it explicit:

| factor | full 2015+ Sharpe | sub-A (<=2020) Sharpe | sub-B (>=2021) Sharpe | note |
|---|---|---|---|---|
| profitability: raw OP | +0.52 | +1.58 | +0.04 | strong -> dead |
| profitability: GP | +0.19 | +1.28 | -0.33 | strong -> negative |
| profitability: core CbOP | -0.09 | +0.76 | -0.46 | strong -> negative |
| investment/CMA (conservative) | -0.35 | **-1.80** | **+0.05** (2022 +11.2%) | weak -> recovered |

(Investment daily obs: A n=784 / 12 folds, B n=1433 / 22 folds, 2022 n=260 / 4 folds, |2022
maxDD| 5.2%.) 2015-2020 was a **growth/quality** regime (profitability paid, conservative-
investment lost); 2021-2026 -- especially the 2022 rate shock -- was a **value** regime
(profitability faded, conservative/low-growth recovered, investment +11.2% in 2022). **Neither
profitability nor investment/value is a persistent all-weather STANDALONE edge in our universe
-- each is a regime-conditional bet.**

**FINDING C -- decisions / meta-conclusion.**
1. **Investment standalone = NO.**
2. **Value (B/P) is NOT worth a further 2015+ test** -- CMA is value-adjacent and would likely
   replicate this regime pattern.
3. **STOP standalone fundamental-factor fishing on the 2015+ single-bear sample.** Every
   additional factor now comes back either decayed or regime-conditional, and regime-conditional
   strategies cannot be validated on one bear (cf. the section-7 PEAD regime-filter salvage,
   rejected for exactly this reason). Two direct counter-cyclical data points (profitability vs
   investment) now **empirically reinforce** the standing conclusion that the daily fundamental
   cross-section is harvested at our scale; the honest next step is a **data-capability
   decision, not another closes-only factor.**

**FINDING D -- data-capability audit (2026-07-17): the honest map of what is testable now.**
- **Only daily equity + fundamentals** on the existing PIT infra is immediately research-testable.
- **Intraday microstructure (Polygon/Massive) is NOT ready:** volume is discarded, no minute
  OHLCV panel, no quotes/NBBO, no spread / Kyle-lambda / VPIN / OFI. Requires plan-entitlement
  confirmation + retaining minute/trade/quote data -- an **infrastructure project**, not a quick
  test.
- **FRED macro is NOT PIT research-grade:** the connector returns only the latest observation --
  no ALFRED vintages / release-date logic / validated histories. A macro-conditioned test
  requires rebuilding it around historical vintages -- an **infrastructure project**.
- So future "different data class" pivots (microstructure, macro) are **infra projects gated on
  effort/budget, not immediate options.**

> **Correction (2026-07-18), discovered while wiring the surprise runner.** The audit above
> implicitly assumed Polygon could price history and that a microstructure pivot was
> engineering-only. Both are wrong:
> - **Polygon's current plan does NOT include historical timeframes:**
>   `/v2/aggs/ticker/{T}/range/1/day/2015-...` returns **HTTP 403 NOT_AUTHORIZED** -- "Your plan
>   doesn't include this data timeframe." So **Polygon cannot price historical backtests;
>   historical pricing REQUIRES EODHD** -- which is why every prior backtest used EODHD and the
>   live bot uses Polygon only for RECENT data.
> - **The intraday-microstructure pivot is infra AND DATA-COST gated, not engineering-only.**
>   Minute/tick history would require a **Polygon PLAN UPGRADE** (a real recurring data cost) ON
>   TOP of the minute-panel + execution-simulation build. FINDING D's microstructure item is
>   re-filed accordingly: infra + recurring data cost, not "just engineering."
> - **EODHD constraint surfaced alongside:** EODHD's ~100k-calls/day limit cannot cover the full
>   event-driven surprise run in one day -- hence the durable-cache, multi-day-resume design
>   (commit `6c53f51`). Exploratory / off-ledger; ledger unchanged (N stays 12).

**Faithful-reuse checks.** The OP/GP/CbOP recap inside the (winsorized) investment run
reproduces the phase-2 numbers **exactly** (0.52 / 0.19 / -0.09), empirically confirming that
the 1/99 winsorization is **order-preserving** (immaterial to the rank-based quintile book) and
that the engine reuse is faithful.

> **Sources:** `results/cashprof_investment_2015plus.json`,
> `results/cashprof_investment_robustness_2015plus.json` (both `"exploratory": true,
> "registered": false`). **Harness:** `cashprof/` + `scripts/run_cashprof_investment.py`.
> **Ledger:** untouched (N stays 12). This addendum edits no prior section.

### Data-quality forensics (2026-07-17): EODHD recent data is CLEAN -> the decay is REAL, not a data artifact -> Sharadar DEPRIORITIZED

Before concluding the decay is real alpha loss, we tested the competing "dirty lens"
hypothesis -- that the profitability/OP/GP post-2020 decay is partly an EODHD data-quality
artifact -- **off-ledger and for free**, via a diagnostic over the 2015+ PIT universe
(`cashprof/dataquality.py` + `scripts/eodhd_fundamentals_quality.py`). Sub-period A
(`period_end <= 2020-12-31`) vs B (`>= 2021-01-01`):

| axis | A (<= 2020) | B (2021-2026) | direction |
|---|---|---|---|
| real-filing-date rate (not proxy) | 90.4% | **99.5%** | B cleaner |
| OP-input coverage (rev + COGS + assets) | 88.2% | **97.2%** | B cleaner |
| mean factor-field coverage (10 fields) | 86.2% | **90.3%** | B cleaner |
| rows | 213,522 | 48,815 | -- |

**Result: EODHD's RECENT fundamentals are CLEANER, not degraded** -- every quality axis
IMPROVES in B, none crosses the 10pp material-drop threshold, so `degrades_post_2020 = false`.
No 2025-2026 recency hole (2026 is a partial year, ~2,266 rows; 2025 ~8,610 rows still at 99.5%
real-filing / 98.2% OP-input). **The "dirty lens / data-quality artifact" explanation for the
factor decay is REFUTED; the decay is very likely REAL alpha loss.**

*Accuracy note on the A bucket:* A = `period_end <= 2020-12-31` includes ALL available EODHD
history (back to the 1980s), not only 2015-2020, so its blended 90.4% real-filing is dragged
down by pre-2015 filings; the strict 2015-2020 window is itself already clean (per-year
real-filing 91% -> 98.5%, 2015->2020), and 2021-2026 is 99.5%+. The "recent is cleaner"
conclusion holds on either framing.

**Decision impact.** This answers the decisive "decay real vs EODHD data-quality" question
off-ledger, so **Sharadar is DEPRIORITIZED / not justified for the decision**: with the recent
data already clean, a longer-history Sharadar test would only confirm a historical, now-harvested
premium (2000/2008 strength is not deployment-relevant when the recent edge is dead). The ~$80
spend is not warranted at this time. **Honest residual:** this rules out the coverage/staleness
form of data-quality issues (the likely one), NOT subtler value-mis-parsing, which would need an
independent-source comparison (Polygon financials / SEC EDGAR); given how uniformly clean the
recent EODHD data is, this residual is low-probability.

**Program conclusion.** The daily fundamental cross-section is **exhausted at our scale** -- now
supported by two counter-cyclical regime findings (profitability vs investment) PLUS this
data-quality check. **Standalone fundamental-factor search is CLOSED.** The GP live paper
forward-test continues (free OOS, tempered expectations). The next research frontier is a
different data class/structure (microstructure, macro) -- infrastructure projects gated on
budget/effort, deferred (see the 2026-07-17 data-capability audit above).

> **Source:** `results/eodhd_fundamentals_quality_2015plus.json` (`"exploratory": true,
> "registered": false`). **Reproduce:** `python scripts/eodhd_fundamentals_quality.py --json
> results/eodhd_fundamentals_quality_2015plus.json`. **Ledger:** untouched (N stays 12). This
> sub-entry edits no prior section.

## Exploratory addendum 2026-07-18: realized execution cost ~52 bps one-way (measured on our OWN live GP fills) -> overnight microstructure-lite lead CLOSED; execution-cost-reduction effort STARTED (OFF-LEDGER)

> **NOT a registered trial.** EXPLORATORY, off-ledger, read-only measurement on live paper-broker
> data. No frozen `params.py`, no `results/test_ledger.json` change, trial count unchanged
> (**12 completed family tests; N = 12**). This sub-entry edits no prior section.

**Motivation.** The microstructure-lite / OVERNIGHT probe (daily-OHLCV overnight-tendency book,
top-25/leg, weekly, dollar+sector-neutral) was the one signal in this program that both survived
its modelled costs and held across sub-periods -- a genuine lead for a months-long intraday
build. Before spending that, we asked the cheap question first: **what does execution actually
cost US?** -- measured against our OWN realized fills rather than a modelled assumption.

**Measurement.** Read-only, from **137 real fills** of the live GP paper book (2026-07-09..07-14).
For each fill we computed signed slippage (POSITIVE = cost) vs (a) that trading day's OPEN and
(b) the prior CLOSE, from EODHD raw daily bars.

**Methodological catch (decisive).** Only **105 of 137** fills executed within the first minutes
of the 09:30 ET open -- the window where "slippage vs the open" is a valid *execution*-cost
proxy. The other **32** filled later intraday or on later days (fill-date split 07-09: 104,
07-10: 8, 07-13: 13, 07-14: 12). So the full-sample "vs open" number (**152 bps** notional-
weighted) is mostly **intraday DRIFT, not execution cost** (a single MARA fill an hour after the
open shows ~+980 bps -- the stock ran up, it was not slippage). The verdict is therefore computed
on the **at-open subset ONLY**; the full-sample figure is reported alongside but is not used.

**AT-OPEN EXECUTION SLIPPAGE (one-way, LOWER BOUND), n = 105:** median **56 bps**, notional-
weighted **52 bps**; implied **round-trip ~104 bps** (2x one-way).

**Comparison.**
- Our backtests charge **15.2 bps** one-way (`peadmc.costs` ADV model at our ~$2k/name size) ->
  reality is **~3.4x more expensive** (verdict: the model is **OPTIMISTIC**).
- The overnight signal's one-way breakeven was **~35 bps** (stress test) -> measured **52 bps** is
  **~1.5x the breakeven**, i.e. the signal does not clear our real execution cost.

**MANDATORY CAVEATS.**
1. Alpaca PAPER fills are **SIMULATED** -- they fill at the prevailing quote, capturing the
   spread but NOT genuine market impact or queue/latency, so **52 bps is a LOWER BOUND** on real
   cost.
2. It reflects **OUR execution style** -- pre-market DAY market orders filling at the 09:30 open,
   the most expensive moment of the day. The honest claim is **"the overnight effect does not
   survive OUR CURRENT execution"**, NOT "the effect is not real".

**Bug found and fixed while producing this (referenced, not a result).** The runner constructed
`EODHDClient` (live fundamentals -- has **no** `get_bars_asof`) instead of `EODHDPriceProvider`,
and a bare `except Exception` silently swallowed the resulting `AttributeError`, so all 137
references came back null with no error surfaced. Fixed (commit `acfbe20`): references are driven
by the FILL DATE and **every miss now carries an explicit reason** (transport error / http code /
symbol-not-found / empty / no-bar-for-date); bars are cached durably with a guard (errors never
cached).

**Consequences (recorded).**
1. **The OVERNIGHT / microstructure-lite lead is CLOSED.** It does not clear our real execution
   cost, so a months-long intraday build (Polygon plan upgrade + minute-panel + execution sim) is
   **NOT justified on this evidence**. Cost of learning this: **days, not months** -- the cheap
   live-fill measurement pre-empted the expensive build.
2. **Program-wide.** Every HIGH-TURNOVER backtest we have produced was flattered by the optimistic
   15.2 bps assumption. This retroactively **STRENGTHENS** the earlier PEAD (sec. 4-5, 14) and
   short-term-reversal cost-wall NO-GOs -- they died even at optimistic costs, so a ~3.4x realized
   cost only widens the margin.
3. **NEW DIRECTION (STARTED, not concluded): an execution-cost-reduction effort.** Cutting
   realized cost from ~52 bps toward ~25 bps would be worth more than most edges we have tested,
   because it lifts **every** strategy and is **directly measurable** on the live GP book.
   Candidate levers (to pursue and measure with the existing fill-cost harness, not yet tested):
   trading away from the 09:30 open (mid-day or the closing auction), marketable LIMIT orders
   instead of pure market orders, and spread-aware name filtering.

> **Source:** `results/live_fill_slippage.json` (`"exploratory": true, "registered": false`).
> **Reproduce (offline replay of the captured fills):** `python scripts/run_fill_slippage.py
> --replay-fills results/live_fill_slippage.json --json results/live_fill_slippage.json`;
> **live:** `python scripts/run_fill_slippage.py --json results/live_fill_slippage.json`.
> **Provenance caveat:** the JSON was regenerated via `--replay-fills` over the real captured
> fills and its `git_commit` field records the PRE-fix hash (`2436aa4`); a live re-run refreshes
> it. **Ledger:** untouched (N stays 12). This sub-entry edits no prior section.

## Exploratory addendum 2026-07-21: intraday execution-window profile + configurable execution mode -> midday/close are ~4-7x cheaper than the open on trades-only proxies; live book switched to midday_market for the 1 Aug natural experiment (OFF-LEDGER)

> **NOT a registered trial.** EXPLORATORY, off-ledger. No frozen `params.py`, no
> `results/test_ledger.json` change, trial count unchanged (**12 completed family tests; N = 12**).
> This sub-entry edits no prior section. Two pieces of work are recorded here: the execution-window
> PROFILE is read-only research (measurement only), while the configurable EXECUTION MODE **is a
> live-path change** (operator-approved) -- additive, off by default, and byte-equivalent to prior
> behaviour unless deliberately set.

**Motivation.** The 2026-07-18 finding was that WHERE (and when) we trade is our single biggest
cost lever: our realized at-open execution cost is ~52 bps one-way (notional-weighted, LOWER
BOUND) vs the 15.2 bps our backtests assume, and the open is the most expensive moment of the day.
Before running a natural experiment that moves execution off the open, we measured the intraday
cost *surface* -- how spread and volume vary by time of day for the exact names we trade -- so the
experiment targets the cheapest window on evidence rather than folklore.

**Measurement.** For the **47** live-GP names (0 unavailable), over **2026-01-01..2026-06-30**, from
minute aggregates, we computed three **trades-only** spread ESTIMATORS per ET time-of-day bucket --
Corwin-Schultz, Roll, and the high-low range -- plus volume share and realized vol. Our plan has no
NBBO, so these are proxies valid for COMPARING times of day, not for absolute spread levels. The
composite proxy below is the mean of the three estimators' bucket means (bps), taken from the
JSON's `conclusion` field:

| ET bucket | composite trades-only spread proxy (bps) |
|-----------|------------------------------------------|
| 09:30-09:35 | 60 |
| 09:35-10:00 | 26 |
| 10:00-11:00 | 16 |
| 11:00-12:00 | 11 |
| 12:00-14:00 | 9 |
| 14:00-15:00 | 9 |
| 15:00-15:45 | 9 |
| 15:45-16:00 | 14 |

The proxy falls monotonically from **60 bps** at the 09:30-09:35 open to a floor of **9 bps** across
12:00-15:45 (cheapest bucket **14:00-15:00**), then rises to **14 bps** in the 15:45-16:00 closing
bucket. Estimated one-way saving from moving execution from the open to 14:00-15:00: **51 bps** on
the proxy; the close is **46 bps cheaper than the open** (14 vs 60) and is relevant because a monthly
rebalance has no intraday urgency. This is an INDEPENDENT corroboration of the 2026-07-18 realized
~52 bps at-open measurement: two different methods (live fills vs a cross-sectional minute-bar
profile) both put the open near ~50-60 bps and both say moving off it is the lever.

**MANDATORY CAVEATS.**
1. `corwin_schultz_bps` / `roll_spread_bps` / `hl_range_bps` are **TRADES-ONLY** spread estimators
   (no NBBO on this plan): reliable for **COMPARING times of day**, NOT for exact spread levels. The
   three estimators disagree on level (e.g. Roll runs far higher than Corwin-Schultz at the open) --
   only the cross-bucket SHAPE is being claimed, and the composite is a convenience average.
2. Single window (**Jan-Jun 2026**), **GP names only** (47 symbols). Not a regime study; not a
   forward test; not a GO/NO-GO or deployment verdict -- a descriptive cost surface.

**The execution-mode change (what shipped, commit `00aabff`; tests `tests/test_execution_mode.py`).**
`execution/mode.py` adds pure, IO-free decision logic for three modes selected via
`settings.execution_mode` (env-overridable; **default `market_on_open`**):
- **`market_on_open`** -- DEFAULT and byte-equivalent to prior behaviour: pre-market DAY market
  orders submitted on approval, filling at the 09:30 open.
- **`midday_market`** -- DAY market orders (pure market, no limit) submitted DURING a configured ET
  window (default **13:00-15:00 ET**, `execution_midday_start_et`/`_end_et`) by a deferred in-session
  job that fires at the window start.
- **`market_on_close`** -- Alpaca MOC (`time_in_force` `cls`), deferred job fires at **15:30 ET**
  (`execution_moc_submit_et`) against the **15:50 ET** Alpaca cutoff (`execution_moc_cutoff_et`).

It is **fail-loud**: `resolve_execution_mode` raises `ValueError` on an unknown mode, and every
refusal (stale thread, not-approved, past-window/cutoff, halted) returns an explicit reason surfaced
via Telegram -- there is **never** a silent fallback to a more expensive order type. Only submission
timing and order type change; signal / risk / approval / kill-switch stay identical. The trade
journal now records per order `execution_mode` and `submission_ts` (both TEXT columns in
`analytics/trade_journal.py`), so realized cost can later be split BY the mode that produced it.

**The 1 Aug natural-experiment plan (PLAN, not a result).** The live book will run
**`midday_market`** for the **2026-08-01** GP rebalance: the operator approves the basket in the
morning as usual, and the deferred job submits the orders at **13:00 ET** by design. This is a
single-rebalance natural experiment against the July at-open baseline. **Step C (afterwards):**
re-run `python scripts/run_fill_slippage.py --json results/live_fill_slippage.json` and compare the
realized July at-open fills (~52 bps notional-weighted one-way) against the August midday fills,
split BY the journal's `execution_mode` field. One rebalance is a small-n **descriptive** comparison
-- directional evidence on whether the profile's ~50 bps proxy saving shows up in real fills -- NOT
a powered test, and no verdict is claimed from it.

> **Source (profile):** `results/execution_window_profile.json`
> (`"exploratory": true, "registered": false`).
> **Reproduce:** `python scripts/run_execution_window.py --json results/execution_window_profile.json`.
> **Provenance caveat:** the JSON's `git_commit` field records `005366a` -- the commit BEFORE the
> `execwindow` harness landed (`cfb1d98`), i.e. the profile was generated from the working tree at
> that hash; a re-run under the committed harness refreshes it.
> **Execution-mode change:** commit `00aabff` (`execution/mode.py`, `tests/test_execution_mode.py`);
> live-path but off by default. **Ledger:** untouched (N stays 12). This sub-entry edits no prior
> section.

## Exploratory addendum 2026-07-25: unexplored-data-class arc -- EODHD entitlement audit -> insider Form-4 cluster-buy study -> the drift is REAL (t=4.6) but DECAYED post-2020; published-anomaly decay now confirmed on a THIRD, independent data class (OFF-LEDGER)

> **NOT registered trials.** EXPLORATORY, off-ledger. Five steps are recorded here and NOT ONE is a
> registered family test: no frozen `params.py` was created (the study's frozen design record is
> deliberately named `insiderbt/design.py` precisely so it cannot be mistaken for a registration),
> `results/test_ledger.json` is untouched, and the trial count is unchanged (**12 completed family
> tests; N = 12**). No DSR gate was evaluated and no GO/NO-GO is claimed -- every verdict word below
> is DESCRIPTIVE. This sub-entry edits no prior section.

**1. Motivation.** The 2026-07-16/17 addenda closed the standalone fundamental-factor search (the
profitability cross-section DECAYED post-2020; investment/CMA is a counter-cyclical regime bet), and
the 2026-07-18 forensics check confirmed the decay is REAL rather than a data artifact. That left a
question that costs nothing to ask and is embarrassing to skip: **what does the entitlement we
already pay for contain that we have never looked at?** Before any infrastructure purchase (a
Polygon intraday upgrade, Sharadar) we audited our own EODHD plan endpoint by endpoint.

**2. Entitlement audit (read-only capability probe, 78 of a 500-call budget).** Each endpoint was
probed for entitlement, historical depth, and whether records carry their own as-of anchor, then
sorted into three classes:
- **(a) ENTITLED + historically deep + PIT-usable** -- candidate hypothesis space: **insider
  transactions** (earliest **2014-05-06**; `reportDate` is the filing date, so laggable), **news
  sentiment** (dated daily series, earliest **2016-02-19**), **index historical constituents** (817
  rows with Start/EndDate), and **historical calendars** (earnings, ipos, splits).
- **(b) ENTITLED but current-snapshot-only or non-PIT** -- not backtestable as-is: the raw news feed
  (entitled but SHALLOW -- the 2015 window came back empty), **short interest** (a snapshot inside
  fundamentals, no history), economic events (200 OK but the tested past window was EMPTY, so depth
  is inconclusive), and macro indicators (**REVISED** series, not first-print).
- **(c) NOT entitled on this plan**: **intraday history -- HTTP 403 on every 1m and 5m probe across
  all five anchors (2005/2015/2020/2023/recent)**, and options (legacy 404 plus a marketplace 403
  add-on).

The (c) result matters beyond this arc: EODHD's marketed "1m since 2004" is an add-on we do not
hold, so **EODHD does NOT relieve the Polygon intraday paywall -- that wall stands** and the
intraday pivot remains recurring-cost gated. Insider Form-4 transactions head the (a) list and were
the lead taken forward: deepest history, a genuine per-record filing-date anchor, and a mechanism
independent of everything we had already tested.

**3. The EODHD insider dead-end, and the EDGAR pivot.** The first preflight attempt used EODHD's
rich filing-level feed, `/sec-filings/{symbol}/form4`, and was **ABANDONED** for two reasons:
1. it returns **404 for EVERY delisted name** -- the feed is **survivorship-biased at the source**,
   which is disqualifying for a methodology whose whole point is the survivorship-free PIT universe
   (pituniverse arm S); and
2. full pagination of the universe needed **~12k calls** against a shared daily quota.

That run was killed without producing a JSON. The pivot was to **SEC EDGAR's own bulk quarterly
"Insider Transactions Data Sets"** (DERA structured data, Forms 3/4/5): free, no quota, and
**delisted issuers are present by construction** -- a 2016 filing by a company that died in 2018 is
still in the 2016 ZIP. Two incidental findings made the pivot cheaper than expected. First,
`SUBMISSION.tsv` carries **`ISSUERTRADINGSYMBOL`**, so the ticker is IN the data and a CIK->ticker
map is unnecessary; this matters because the planned mapping source did not exist -- **no cached
EODHD payload retains a CIK** (the fundamentals caches hold distilled PIT rows; `eodhd_raw_history/`
is price and split data), recorded in the preflight JSON rather than worked around. Second, the ZIP
URLs must be **discovered** from the SEC page: the newest quarter sits under a different path prefix
than the rest, so constructed URLs 404.

**4. Coverage preflight -- both pre-declared floors PASS with margin.** 46 of 46 quarters
(2015Q1..2026Q2) parsed, zero failures, over the PIT tier1+2 universe including delisted episodes.
Floors were fixed before the run:

| readout | floor | observed | verdict |
|---------|-------|----------|---------|
| monthly P-buy breadth (distinct tier1+2 names/month with >= 1 code-P buy) | median >= **25** | median **85** (p25 60, p75 120, min 30, max 395; 132 months) | **PASS** |
| non-overlapping cluster events, 2015-2026 | >= **150** | **4,042** | **PASS** |

Supporting: open-market purchases (code **P**) are only **3.83%** of 2,158,250 in-universe
non-derivative transactions (82,706 buys) -- rare, as expected, since S/A/F/M dominate. The **PIT gap
(FILING_DATE - TRANS_DATE) is median 2d, p90 4d, p99 73d**, so disclosure is fast enough to trade on.
Ticker-join coverage was **97.5% of alive** and **82.0% of delisted** tier1+2 codes; 217 negative
gaps and 891 implausible transaction years were counted as filer data bugs and never repaired. The
finding that shaped the next step: **delisted names are 15.7% of P-buys but 21.3% of cluster events**
-- insiders cluster-buy disproportionately into names that later die, so a falling-knife leg had to
be measured separately rather than averaged in.

**5. The event study (frozen design, no free parameters).** Design fixed in `insiderbt/design.py`
BEFORE the run: the preflight's cluster definition unchanged (**>= 2 distinct reporting owners by
`RPTOWNERCIK`, each with >= 1 code-P non-derivative buy in the same issuer within 30 days**,
non-overlapping per issuer, original Form 4 only with 4/A amendments excluded); **entry at the OPEN
of the first trading day after the event date**; **hold 60 trading days**, single value, no sweep;
**beta-1 SPY hedge** on net exposure; **peadmc's ADV cost model** with the 10% participation cap,
1.0x gross cap, $100k book, 1% per name, and total-return prices -- all matched to peadmc/C2 by
reading it, and peadmc imported READ-ONLY. One ambiguity was resolved before running and recorded in
the JSON: the event date is the **MAX filing date over the buys of the first TWO DISTINCT owners**,
not the completing buy's own filing date, because a delinquent first filer would otherwise let us
trade before the cluster was public. Walk-forward geometry is peadmc's (252/5/126/126, entry-date
attribution); since there are no free parameters the IS block **selects nothing** and the folds exist
purely as OOS bookkeeping.

**The drift is REAL.** Event-level **market-adjusted CAR at hold-60: mean +2.47%, t = 4.63, n =
3,735** (raw, unadjusted: +7.49%, t = 13.05). The diagnostic trajectory rises through the horizon
(h5 +0.19% t 1.45; h20 +0.85% t 4.07; h40 +0.80% t 2.44; h60 +2.47% t 4.63). This is not a marginal
result and it is not being disputed.

**The pre-declared DECAY GATE FAILS.** Split by event ENTRY date, floor **net Sharpe >= 0.3 in BOTH
halves** (">0" explicitly does not count):

| half (by entry date) | events | net Sharpe | verdict |
|----------------------|--------|-----------|---------|
| **A**, <= 2020-12-31 | 2,151 | **+0.462** | PASS |
| **B**, >= 2021-01-01 | 1,812 | **-0.245** | **FAIL** |

The rest of the pre-declared table, full sample, hedged and net of ADV costs: **net Sharpe 0.215**,
PF 1.036 daily (1.794 per trade), **47.8% positive months** of 138, **maxDD 33.4%**, **|aligned beta|
0.060**, 3,425 round trips; gross-of-cost 0.266; stitched-OOS across 21 folds **0.374** (3,572 events
in an OOS block, 391 outside any). The **unhedged** book looks better -- **Sharpe 0.629 -- but at
beta 0.587**: that is market exposure, not alpha, which is exactly what the hedge strips out and why
the hedged figure is the honest one (the same "beta in disguise" pattern as sections 4-5 and 13).

**Alive vs delisted, and the 2022 bear.** The falling-knife leg pays nothing:

| leg | events | CAR-60 market-adj | t |
|-----|--------|-------------------|---|
| alive | 3,194 | **+2.84%** | 4.64 |
| delisted-ever | 769 (19.4%) | **+0.95%** | **0.91** |

The delisted leg's drift is **indistinguishable from zero** -- insiders buying into dying names do
not get paid, which is the economically interesting half of the survivorship story. 22 positions hit
the stale-price exit, all 22 delisted-flagged, exiting at the LAST AVAILABLE adjusted close exactly
as peadmc/peadbt do (delisting proceeds remain unavailable and are never fabricated). In the **2022
bear (2022-01-03..2022-10-14)** the effect vanishes on both readings: the 315 events ENTERING in the
window have **CAR-60 +0.08%, t = 0.07**, and the book's in-window return is **net Sharpe -0.50**
(-4.01%, maxDD 9.38%). Costs: **12.2 bps modeled one-way** at our size, **24.4 bps under the 2x
stress (net Sharpe 0.165)**; participation is tiny (median 0.0017% of ADV, max 0.22%, **0% capped**),
so capacity is NOT the binding constraint here. The standing caveat from 2026-07-18 applies and is
carried in the JSON: **realized cost ran ~3.4x modeled on our live GP fills** (~52 vs ~15 bps), so
even the 2x column is optimistic rather than a worst case.

**6. MANDATORY honesty notes.** Two corrections were made mid-run, both AFTER first numbers were
seen. Neither moved a pre-declared bar (the 0.3 floor and the 30-day/2-owner signal definition were
untouched), both are code-correctness fixes of the kind the house rule explicitly permits, and both
are recorded in the JSON with before/after values:
1. **Decay-half measurement basis.** A half-sample book scored across the whole 2015-2026 range sits
   flat for the other half, and those zero rows are not neutral: they scale the mean by the active
   fraction k but the standard deviation by only sqrt(k), deflating Sharpe by ~sqrt(k) (about 0.71 at
   k = 0.5) and making the declared floor harsher than declared. Each half is now measured on its
   ACTIVE window [first entry, last exit]. This raised A (**0.326 -> 0.462**) and **lowered B
   (-0.169 -> -0.245)** -- i.e. it moved B **AGAINST** the hypothesis. The verdict is unchanged and
   both bases are reported side by side under `full_range_diluted`.
2. **An off-by-one in the aligned-beta computation**, caught only because the reported unhedged beta
   of **-0.05** was implausible for a long-only equity book. Slicing the book and SPY return series
   to `[:n]` defeated `trailing_beta`'s end-alignment and paired each book return with the PREVIOUS
   day's market return. It left the near-zero-beta HEDGED curve looking fine (0.060) while reporting
   the unhedged book as -0.05 instead of its true **0.587**; Sharpes were unaffected. A regression
   test now asserts a unit-beta book reports 1.0 and a half-beta book 0.5 -- the hedged-only case
   would never have caught it.

Exclusions, all counted rather than silent: **7,765 clusters -> 4,073 events after the PIT membership
gate** (3,692 dropped because the issuer was not a tier1+2 member on the event date) **-> 3,963 after
peadmc's frozen price-validation guard** excluded 56 names (a total-return `adjusted_close`
underflowing toward ~0.001 would buy ~1e6 shares and blow up the additive dollar book). Inside the
engine: 132 events unpriceable at the entry open, 406 blocked by the gross cap, 126 with no usable
ADV -- skipped, never given a synthetic price or a guessed ADV. Also disclosed: 224 P-buys carried
implausible transaction years and were dropped as filer typos.

**7. Consequences (recorded).**
1. **The insider cluster-buy lead is CLOSED as a standalone edge.** No registered test will be funded
   on this evidence: the tradeable book fails the pre-declared decay gate in the half that matters
   for deployment. Two salvage routes are **REJECTED IN ADVANCE as cherry-picking**, stated here so
   they cannot be reopened later as if they were new ideas: (i) **alive-only filtering** -- dropping
   delisted names would raise the headline CAR, but survivorship-free measurement is the entire point
   of the PIT universe and the delisted leg's t = 0.91 is a FINDING, not noise to be filtered; and
   (ii) **A-half salvage** -- reporting the +0.462 pre-2021 book, or fitting a regime filter that
   happens to sit out B, is precisely the move section 7 already rejected for the PEAD-short regime
   filter. A published anomaly that worked until it was arbitraged away is not a strategy.
2. **META-FINDING (the durable result of this arc).** Post-publication decay is now confirmed on a
   **THIRD, mechanistically INDEPENDENT data class**: accounting profitability (2026-07-16),
   corporate investment / asset growth (2026-07-17), and now insider trading behaviour (2026-07-25).
   These share no common input -- one is an income-statement ratio, one a balance-sheet growth rate,
   one a regulatory disclosure of human transactions -- and all three show the same shape: a real,
   statistically strong effect in the older half that does not survive into the recent half at our
   scale. The honest generalization is therefore **not** "fundamentals are exhausted" but **"PUBLISHED
   anomalies are exhausted at our scale"**, which is a statement about crowding and our cost base
   rather than about any one data class. This **further strengthens the execution-cost-reduction
   frontier** (2026-07-18/21): a lever that lifts every book and is measurable on the live GP fills
   is worth more than continuing to sample from a population of effects that keeps failing the same
   way.
3. **Remaining audit leads: PARKED, not pursued.** (i) **News-sentiment series** (entitled, dated
   daily, back to 2016-02-19) -- the blocker to resolve FIRST is **vendor-backfill risk**: a
   sentiment score stamped with an old date but computed later is look-ahead that no amount of
   lagging repairs, so any use requires establishing that the series is first-print. (ii)
   **Historical index constituents** (817 rows with Start/EndDate) -- the **infrastructure** value is
   real (an independent cross-check on pituniverse membership and on our delisting handling), but the
   index add/delete alpha is long-published and likely dead, and the JSON records that **announcement
   dates are absent** while only effective dates are present, which is the wrong anchor for an
   event study.

> **Sources (all `"exploratory": true, "registered": false`).**
> 1. `results/eodhd_entitlement_audit.json` -- committed in **`1f08bd6`**. **Reproduce:** `set -a;
>    source .env; set +a; venv/bin/python scripts/probe_eodhd_entitlement.py`.
> 2. `results/insider_coverage_preflight.json` -- committed in **`392ee01`**. **Reproduce:** `python
>    scripts/preflight_insider_coverage.py`.
> 3. `results/insider_cluster_exploratory_2015plus.json` -- committed in **`ab3a835`**.
>    **Reproduce:** `python scripts/run_insider_cluster.py` (package `insiderbt/`, design record
>    `insiderbt/design.py`, tests `tests/test_insiderbt.py`).
>
> **Provenance caveat (same pattern as the 2026-07-18/21 entries).** Each JSON's internal
> `git_commit` field records HEAD at RUN time, which is NOT the commit that contains the file:
> the audit records `620f635` (the preceding commit), the preflight records `51470f3` and the study
> records `0322985` -- both of those are pre-amend hashes of their own commits and are now
> ORPHANED (amended into `392ee01` and `ab3a835` respectively, after the corrections in note 6). The
> commits listed above are authoritative for "which commit contains this evidence"; a re-run under
> the committed code refreshes the internal field.
>
> **Ledger:** untouched -- `n_completed_family_tests` = 12, `n_registered_family_tests` = 12,
> `next_registration_trial_count` = 13. **N stays 12.** No `params.py` was created or modified. This
> sub-entry edits no prior section.
