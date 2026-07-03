# New-hypothesis proposal memo (2nd committee) -- July 2026 (b)

**Status: PROPOSAL / pre-registration DRAFT for review. NOT registered, NOT run. No params
committed, no ledger increment, no backtest. Every figure below is either a published-
literature citation or a pre-registered threshold -- none is a result.**

Scope: 2-3 new pre-registered hypotheses for the PIT-universe phase, following the closed
six-family search + two replications + the survivorship-delta experiment
(`edge-research-log.md` sections 1-12; nine completed pre-registered tests, zero all-weather
survivors). Two findings frame this memo:

1. **The binding gap is still all-weather.** Every edge found inverts below SPY's 200-day MA.
2. **The survivorship-delta experiment (section 12) closed one door and pointed at another.**
   Removing survivorship bias did NOT rescue PEAD-short (immaterial delta, mildly *flattering*
   in the survivor-only control). So the next bet is NOT "the same signal on a better
   universe" -- it is a *different structural family* in the *population where the literature
   actually locates the edge* (smaller, less liquid names), with the honest question made
   central: **does anything survive realistic, ADV-based costs?**

---

## 0. Data audit -- what NOW exists (verified in `connectors/` + `pituniverse/`)

The audit has moved materially since the 1st memo. What is newly available:

| Capability | Now verified available | Still NOT available |
|---|---|---|
| EODHD EOD (`eodhd_connector.py`, `eodhd_local_history.py`) | Full-history daily **close, volume, adjusted_close**, point-in-time; **TOTAL-RETURN** (`adjusted_close`) and **split_only** modes; depth to the 1990s | Intraday / quoted spreads / tick; open-auction execution |
| PIT universe (`pituniverse/`, `results/universe_manifest.json`) | **Survivorship-free** quarterly membership incl. delisted names; **dollar-volume tiers** (t1 1..500, t2 501..1500, t3 1501..3000); **episode-keyed membership gate** (`membership.py`, no look-ahead) | Point-in-time GICS (sector = today's snapshot, disclosed) |
| Volume / liquidity | **Daily dollar volume** for every name (it is the ranking variable) -> a real **ADV-based cost model** is finally possible | Borrow / locate / short-availability feed |
| Earnings | EODHD `actual_eps`/`consensus_eps`/`report_date`/`timing`, audited to 2014 | PIT fundamental *statements* (quality/accruals) -- snapshot only -> restatement/look-ahead hazard -> **unavailable-in-spirit** |
| History depth | **2015-2026** -> multiple independent bears (Q4-2018, 2020 crash, 2022) -- the one-bear crutch of the 1st memo is gone | -- |

**Consequences enforced below:** total-return pricing is the primary convention for these NEW
hypotheses (methods addendum d); no PIT-fundamental factors; any short book must disclose that
borrow is unmodelled and stress it; cost realism is now testable and therefore MANDATORY for
the smaller-cap books.

### New pre-registered gates common to all three (fixed here, before any run)

- **Pricing:** TOTAL-RETURN primary (methods addendum: it is what an investor earns and it
  charges the short its dividends); split_only reported as a pre-declared secondary column,
  never selected on.
- **Universe:** episode-keyed PIT membership (`pituniverse/membership.py`) -- a name is
  tradeable on date d iff it is in the snapshot EFFECTIVE for d's quarter (dated Q -> Q+1).
  No look-ahead; delisted names included; delisting handled per `pituniverse/params.py`
  (exit at last close, proceeds unavailable, distressed-financing flatter disclosed).
- **Walk-forward:** train 252 / **embargo 5** / test 126 / step 126; IS picks by net Sharpe,
  OOS judges the stitched curve; grid <= 8 combos fixed in-module before the run.
- **Bars (stitched OOS):** net Sharpe > 0.3 - PF > 1.05 - %positive windows > 60 - maxDD <=
  15% - **aligned** point-in-time |beta| vs SPY < 0.15.
- **DSR (anti-p-hacking, `results/test_ledger.json`, `dsr-rule.md`):** every verdict reports
  the Deflated Sharpe Ratio against the ledger's trial count AT REGISTRATION; **a GO
  additionally requires DSR >= 0.95.** The ledger stands at 9; registering C1 makes N=10, and a
  subsequent C2 registration makes N=11. (C3 is rejected and never registers.) The ledger
  increments at registration, not at result time.
- **No strictly-unseen window remains for daily-close data.** 2022-2026 was seen by the
  originals (sections 1-9), 2015-2021 by the replications (sections 10-12); any 2015-2026 test
  reuses closes the program has already looked at. That reuse is PRICED by the DSR ledger's
  trial count -- which is exactly why DSR gating is MANDATORY here, not optional.
- **Regime gates DEFINED PER WINDOW.** For the primary 2015-2026 window: the all-weather label
  requires **SPY-below-200dMA-days net Sharpe >= 0**; the calendar legs **Q4-2018
  (2018-10-01..2018-12-24)**, **2020 crash (2020-02-19..2020-03-23, LOW-N -- reported, never a
  sole basis)** and **2022 bear (2022-01-03..2022-10-14)** are each reported; below-gate ->
  NO-GO, no filter salvage (section 7 precedent). Any secondary window defines its own gate
  before its run.
- **ADV-based cost model (C2, C3 -- the point of those tests).** Per side:
  `cost = half_spread(tier) + k * sqrt(participation)`, `participation = order$ / ADV$`,
  where ADV$ = trailing-21d median dollar volume (from the universe data), `half_spread` is a
  FIXED per-tier estimate (t1 5 bps, t2 15 bps, t3 40 bps -- disclosed, since quoted spreads
  are unavailable), and `k` (square-root impact, Almgren-style) is fixed before the run. A
  hard **participation cap** `p_max = 10% of ADV`: a target weight that would exceed it is
  SIZED DOWN to the cap and the capped capacity is disclosed. A **2x-spread + 2x-k stress
  column** is reported alongside. C1 (liquid tier1+2) uses the standard 5 bps/side + the same
  stress; ADV capping still applies.
- **Shorts:** 50 bps borrow headline + 300 bps stress; for tier2/3 shorts, borrow is
  explicitly disclosed as UNMODELLED reality (HTB spikes, buy-in) -> the hedged-long form is
  treated as the honest deployable variant.
- **Stopping rule:** one run per hypothesis per window; on a fail, one pre-declared robustness
  table is reported; the verdict is not revisited. No sweeps.

---

## C1 -- Defensive low-VOLATILITY cross-section (H1b), sector-neutral, dollar-neutral

**1. Economic thesis.** Low-risk stocks earn higher risk-adjusted returns than high-risk
stocks: the empirical security-market/volatility line is too flat. The mechanism is
structural, not a quickly-arbitraged mispricing -- leverage-constrained and benchmark-relative
investors (min-vol mandates aside) will not lever safe assets, so they overpay for volatile
lottery-like stocks and underpay for boring ones (Baker-Bradley-Wurgler). Crucially for the
all-weather requirement, the effect is **defensive and counter-cyclical**: low-vol names
outperform *most* when volatility spikes and markets fall -- the exact regime where every
edge this program found inverted. That is the appeal; it is also (see failure mode) the trap.

**Why this is NOT a re-tread of section 8 (BAB / H1) -- stated explicitly.**
- **Different sort variable.** H1 sorted on market **beta**; C1 sorts on **realized
  volatility** (total, and idiosyncratic as a diagnostic). Low-vol and low-beta are correlated
  but distinct anomalies -- the vol effect is empirically stronger and more robust than the
  beta effect (Baker et al.; Ang et al.'s idio-vol puzzle is specifically a *volatility*, not
  a beta, result).
- **Different construction -- and this is the FIX for H1's fatal flaw.** H1 engineered ex-ante
  beta neutrality by **scaling the legs by shrunk beta** (long x 1/beta_L, short x 1/beta_H);
  that scaling LEAKED -- section 8 measured aligned beta -0.28 short-market every fold, so the
  "hedge" WAS the position. C1 uses **NO leg scaling**: equal-weight, **dollar-neutral** legs.
  The `|aligned beta| < 0.15` gate is RETAINED but as a pass/fail GATE, not an engineering
  target -- we do not manufacture beta-neutrality, we *test* for it and fail the book if it is
  absent.
- **Different universe and window.** PIT **tier1+2** (top-1500 by dollar volume, survivorship-
  free, mid-caps included) over **2015-2026 (three bears)**, not the 455 current-name large
  caps over one bear (2022+) of section 8.

*Motivating context only (not evidence):* the H2 replication (section 11) incidentally found
residual momentum was counter-cyclical (positive on SPY-below-200dMA days) in this universe --
consistent with defensive factors carrying their weight in bears. That observation motivates
looking at an explicitly defensive sort; it is not support for this specific signal.

**2. Academic support.**
- Ang, Hodrick, Xing & Zhang (2006), *The Cross-Section of Volatility and Expected Returns*, JF; and (2009), JFE (international) -- the idiosyncratic-volatility puzzle.
- Blitz & van Vliet (2007), *The Volatility Effect*, JPM -- the low-vol premium as a standalone strategy.
- Baker, Bradley & Wurgler (2011), *Benchmarks as Limits to Arbitrage*, FAJ -- why benchmark-relative mandates leave it un-arbitraged.
- Clarke, de Silva & Thorley (2006), *Minimum-Variance Portfolios in the U.S. Equity Market*, JPM.
- Asness, Frazzini & Pedersen (2014), *Low-Risk Investing Without Industry Bets*, FAJ -- the effect survives *within* industries (the sector-neutral construction here).
- Honest counter-cite: Novy-Marx (2014), *Understanding Defensive Equity* (NBER WP) -- much of "defensive" performance is a repackaged size/quality/industry tilt, and post-2010 min-vol ETF crowding compressed the liquid-universe premium. This is the paper C1 is most likely to confirm.

**3. Exact signal (available data only).** On rebalance date d (point-in-time, total-return
closes): for each PIT-member name, `vol_i` = annualized std-dev of trailing daily returns over
the vol window. Primary sort = **total realized volatility -- the ONLY sort in the grid.** The
**idiosyncratic**-vol variant (std-dev of residuals from the same SPY + ex-self sector
regression used in `resmom/`) is a REPORTED-ONLY diagnostic, run once at the chosen combo and
never selected on. Sector = EODHD snapshot (disclosed non-PIT caveat; `sector=None` excluded).
No other data.

**4. Portfolio construction.** Within each sector, rank by `vol`; **long bottom quintile (low
vol) / short top quintile (high vol)**, equal-weighted within legs, per-name cap 1%,
**DOLLAR-neutral** (each leg gross = gross/2), gross 2.0x, rebalance every 21 trading days. No
beta scaling. Episode-keyed PIT tier1+2 membership. Shorts 50 bps borrow + 300 bps stress
(liquid names, borrow generally available). Diagnostics (reported, never selected on): (a) the
same book WITHOUT sector neutrality; (b) the H1-style **beta-scaled** variant, to demonstrate
the section-8 leak is avoided by the dollar-neutral choice.

**5. Validation plan.** Additive `lowvol/` package reusing `resmom/`'s panel + fold machinery
(residual math already exists for the idio-vol diagnostic). Total-return primary, split_only
secondary. Walk-forward 252/5/126/126. Grid (fixed, **4 combos**): vol window {63, 252} x leg
width {quintile, tercile} -- total-vol sort only; the idiosyncratic-vol book is a reported-only
diagnostic OUTSIDE the grid. Regime gate per the 2015-2026 window (above). DSR at N=10.

**6. Pre-registered success criteria.** Common gates verbatim + DSR >= 0.95 (N=10) for a GO +
the all-weather regime gate (SPY-below-200dMA net Sharpe >= 0). Turnover check: net Sharpe must
survive doubling slippage to 10 bps (a 21-day book should be insensitive).

**7. Biggest failure mode.** **It is a short-beta bet in disguise, surfaced by the gate.**
Low-vol stocks *are* low-beta; a dollar-neutral long-low-vol / short-high-vol book is
structurally net-short beta, so in a mega-cap-led bull (2023-25) it is short-market exactly
when SPY rips -- the section-8 failure re-entering through the sort variable rather than the
scaling. The retained `|beta| < 0.15` gate is *designed* to catch this, which means the single
most likely outcome is an honest **beta-gate NO-GO** (or, if beta passes, a crowded-to-zero
sub-bar average per Novy-Marx). Either way the value is a clean answer on whether a defensive
sort can be market-neutral in this universe -- something the program has not yet established.

---

## C2 -- Small/mid-cap PEAD (tier2/3): does the drift survive REALISTIC costs?

**1. Economic thesis.** Post-earnings-announcement drift -- prices under-react to earnings
surprises and drift in the surprise direction for weeks -- is one of the most replicated
anomalies in finance, and the literature is unambiguous that it is **concentrated in small,
under-covered, illiquid names** (slow information diffusion, limited attention, high limits to
arbitrage). The program tested PEAD only in LARGE caps (section 3 long -> bull beta; section 4
short -> bull-conditional). Tier2/3 is where the drift is documented to be strongest. But the
same literature warns the drift lives *precisely where trading costs are highest*, so the
hypothesis under test is deliberately narrow and adversarial: **not "is there drift" (there is)
but "does any construction survive a realistic, ADV-participation-capped cost model."** This is
the first test the platform can even pose honestly, now that volume data exists.

**2. Academic support.**
- Ball & Brown (1968), JAR -- the original drift.
- Bernard & Thomas (1989, JAR; 1990, JAE) -- drift is delayed response, concentrated in small caps.
- Foster, Olsen & Shevlin (1984), TAR -- magnitude by firm size.
- Hirshleifer, Lim & Teoh (2009), JF -- limited attention drives under-reaction.
- Honest counter-cite / the crux: Chordia, Goyal, Sadka, Sadka & Shivakumar (2009), *Liquidity and the Post-Earnings-Announcement Drift*, FAJ -- PEAD returns are concentrated in the *most illiquid* stocks and are **largely eliminated by realistic trading costs**; the drift is, in effect, an illiquidity premium. C2 is built to confirm-or-refute exactly this on our data.

**3. Exact signal (available data only).** Standardized earnings surprise from EODHD
(`actual_eps` vs `consensus_eps`), the section-3/4 signal, applied to episode-keyed PIT
**tier2/3** members. Long positive-surprise / short negative-surprise, entered at the
post-announcement close (`peadbt/events.entry_index` semantics: BeforeMarket -> report-date
close, AfterMarket -> next), held the drift horizon. Total-return closes.

**4. Portfolio construction. The HEADLINE construction is fixed NOW: hedged-long** (long
positive-surprise + a beta-1 SPY short -- the honest deployable form, no borrow on the alpha
leg). Two PRE-DECLARED SECONDARIES are reported but can NEVER be the headline: (ii)
dollar-neutral long/short; (iii) market-neutral short + SPY hedge (section-4 form). Sizing:
`notional_pct 0.01` capped by the **ADV participation cap**
(p_max 10% of trailing-21d ADV) -- a thin tier3 name simply cannot hold the full weight, and
the capped capacity is disclosed. Costs per the ADV model above. **Borrow reality disclosed:**
tier2/3 shorts are frequently hard-to-borrow; the short and dollar-neutral variants are
reported with the 300 bps stress AND an explicit "borrow unmodelled" caveat, so the
hedged-long is the variant that can earn a clean GO.

**5. Validation plan.** Additive `peadmc/` reusing `peadbt/` almost unchanged (event loop +
the new PIT gate + the ADV cost model). Walk-forward 252/5/126/126, entry-date fold
attribution. Grid (fixed, **4 combos**): hold {40, 60} x threshold {0, 0.05} -- construction is
FIXED to the hedged-long headline and LEAVES the grid; the two secondaries are reported outside
it. Regime gate per window. DSR at N=11. Pre-declared diagnostic
(reported, never selected on): the **gross-of-cost** curve alongside the net -- the size of the
gross-to-net gap IS the finding.

**Registration prerequisite (fixed NOW).** Before C2 can register, the earnings-depth audit
(`results/eodhd_earnings_depth_audit.json`, currently large-cap only) is EXTENDED to a tier2/3
sample (~100 names, 2015-2026): per-year `pct` non-null actual+estimate, report_date, and
timing. **Coverage floor, fixed now:** any year with < 70% actual+estimate coverage in that
sample is TRIMMED from C2's window AT REGISTRATION (not after seeing results). This bounds the
tier2/3 data-integrity drag before a single backtest, and the trimmed window is what the DSR
and the bars are evaluated on.

**6. Pre-registered success criteria.** Common gates verbatim, **evaluated NET of the ADV cost
model**, + DSR >= 0.95 (N=11) + survival of the 2x-spread/2x-impact stress column. A variant
that is GO gross but NO-GO net is recorded as NO-GO (that is the whole test).

**7. Biggest failure mode.** **Death on costs -- the near-certain, and still valuable,
outcome.** Chordia et al. predict the drift's net alpha in the illiquid names where it is
strongest is ~0 after realistic costs; our participation cap makes that concrete (you cannot
trade enough of the thin names to matter, and pay dearly for what you do). Second: tier2/3
**earnings coverage/quality** on EODHD is thinner and noisier than large caps (missing
consensus, stale dates) -- a data-integrity drag distinct from costs, which the audit-to-2014
does not fully cover below the large-cap set. The most probable verdict is a net NO-GO with a
large gross-to-net gap -- a definitive, publishable-to-ourselves answer on capturability.

---

## C3 -- Tier3 short-term (weekly) reversal, cost-aware

**1. Economic thesis.** Short-horizon (weekly) cross-sectional reversal -- past-week losers
outperform past-week winners -- is compensation for **providing liquidity** to
uninformed-flow-driven price pressure (Nagel): the premium spikes with volatility and is
strongest in illiquid names. Section 2 killed *daily residual reversal in large caps*, but the
literature is explicit that reversal is a liquidity-provision return that lives in the illiquid
tail (tier3), where section 2's large-cap death does not govern. The test is, again, purely
adversarial: **does a weekly tier3 reversal survive net-of-ADV costs** -- and this is the
hardest of the three, because reversal's own mechanism is that you are paid the spread you must
also pay.

**2. Academic support.**
- Lehmann (1990), *Fads, Martingales, and Market Efficiency*, QJE; Jegadeesh (1990), JF -- weekly/monthly reversal.
- Nagel (2012), *Evaporating Liquidity*, RFS -- short-term reversal = liquidity-provision return, rises with VIX, concentrated in illiquid stocks.
- Da, Liu & Schaumburg (2014), *A Closer Look at the Short-Term Return Reversal*, RFS -- residual reversal is stronger and cleaner.
- Avramov, Chordia & Goyal (2006), *Liquidity and Autocorrelations in Individual Stock Returns*, JF.
- Honest counter-cite: Nagel (2012) himself -- the premium IS the compensation for bearing costs/inventory risk; a strategy that PAYS the spread cannot capture the return that is *made of* the spread. C3 is the most likely of the three to be self-defeating by construction.

**3. Exact signal (available data only).** Weekly (every 5 trading days), point-in-time:
`score_i` = negative of the trailing 5-day residual return (residual vs SPY + ex-self sector,
as in `resmom/`), so recent losers score high. Total-return closes. Tier3 PIT members only.

**4. Portfolio construction.** Within sector, long top-quintile score (recent losers) / short
bottom-quintile (recent winners), equal-weighted, DOLLAR-neutral, gross 2.0x, **rebalance
weekly**. ADV participation cap 10% (binding hard in tier3). Costs per the ADV model, at ~5x
the turnover of a monthly book -- the cost drag is the dominant term by design.

**5. Validation plan.** Additive `revwk/` reusing the `resmom/` residual panel. Walk-forward
252/5/126/126 (weekly rebalance inside folds). Grid (fixed, <=8): lookback {5, 10} x leg width
{quintile, tercile} x {raw, residual}. Regime gate per window. DSR at N=12.

**6. Pre-registered success criteria.** Common gates NET of the ADV model + DSR >= 0.95 (N=12)
+ survival of the 2x-cost stress. Turnover is reported but not gated (weekly is inherent).

**7. Biggest failure mode.** **Costs, decisively -- and the mechanism guarantees it.** Weekly
turnover x tier3 spreads/impact x a hard participation cap almost certainly makes the net curve
a scaled-down negative of the gross; Nagel's result is that the gross premium is the market's
payment for the very liquidity provision that costs money to supply. This is the highest-
turnover, highest-overfitting-surface, lowest-capacity candidate. The honest prior is a net
NO-GO before the run.

---

## Considered and rejected before proposal (data or mechanism grounds)

- **Quality / profitability / accruals in tier2/3** (Novy-Marx 2013; Sloan 1996): the strongest
  all-weather literature, but still requires **PIT fundamental statements** the feed does not
  provide (snapshot only -> restatement/look-ahead). *Unavailable-in-spirit*, unchanged from the
  1st memo. First choice the day a PIT statements feed appears.
- **Distress / delisting short** (Campbell-Hilscher-Szilagyi 2008): directly tempting given the
  new delisted universe, but the section-12 experiment just showed the delisted-name short P&L
  is positive gross yet risk-destroying, AND borrow on distressed names is unmodelled and
  brutal -- the exact FLATTER risk we disclosed. Rejected until a borrow feed exists.
- **Lottery / MAX short** (Bali-Cakici-Whitelaw 2011): same squeeze-in-bears profile as
  short-PEAD; overlaps C1's high-vol short leg anyway. Rejected as a standalone.
- **Total-return (non-residual) momentum in tier2/3**: raw momentum is the crash-prone,
  regime-conditional form section 9's diagnostic already flagged; no all-weather claim.
  Rejected.

---

## Self-critique -- scoring (1-5, 5 = best; complexity 5 = simplest; overfit-risk 5 = lowest risk)

| Criterion | C1 low-vol | C2 small-cap PEAD | C3 tier3 weekly reversal |
|---|---|---|---|
| Economic plausibility | 4 -- defensive, counter-cyclical, doesn't invert in bears | 4 -- deep, replicated drift; strongest exactly where proposed | 3 -- real premium, but self-defeating for a cost-payer |
| Literature support | **5** -- 20+ yrs, within-industry variant published | **5** -- Ball-Brown to Chordia, foundational | 4 -- solid, but net capturability contested by its own authors |
| Data availability | **5** -- total-return closes only | 3 -- earnings + volume, but tier2/3 earnings coverage thin | 3 -- closes + volume, tier3 data quality shaky |
| Implementation complexity | 4 -- reuse resmom panel; simple sort | 3 -- PIT gate + ADV cost model + wide earnings fetch | 3 -- weekly rebalance + ADV model + residual panel |
| Overfitting risk | 4 -- parameter-light, 4-combo grid | 4 -- fixed SUE signal, 4-combo grid | **2** -- weekly, tier3, largest cost/turnover surface |
| P(survives honest walk-forward) | 3 -- likely short-beta-in-disguise -> beta-gate NO-GO | 2 -- likely net NO-GO on costs (that IS the test) | **1** -- near-certain death on costs by construction |
| **Total** | **25** | 21 | 16 |

**Ranking: C1 (low-vol) > C2 (small-cap PEAD) > C3 (tier3 weekly reversal).**

**Rejected: C3 (tier3 weekly reversal).** Not because the reversal premium is fictional, but
because the platform cannot capture it and the mechanism says so: reversal returns are the
market's payment for supplying liquidity, and a backtest that pays realistic ADV-based costs is
paying the very spread the premium is made of. Add the highest turnover, the largest
overfitting/cost-estimation surface, and the shakiest tier3 data, and its most likely honest
outcome is a net NO-GO we can already predict. A hypothesis whose failure we can forecast
before the run, and whose rare GO would most likely be a cost-model artifact, is not worth a
ledger slot. Dropped.

**Recommendation.** Take **C1 and C2 forward, C1 first.** They are complementary and each
attacks a *different* one of the program's two open questions: **C1** is the cleanest available
test of whether a *defensive, market-neutral* sort can be all-weather in this universe (the
binding gap since section 1); **C2** is the first honest test of whether a well-documented
drift **survives realistic costs** in the population where it is documented (the question the
new volume data finally lets us ask). Both use total-return pricing, the episode-keyed PIT
universe, embargoed folds, per-window regime gates, and the DSR bar.

Honest prior, for the record: given the program's base rate (nine tests, zero all-weather
survivors) and the specific failure modes above -- C1's short-beta-in-disguise, C2's
death-on-costs -- the single most probable outcome for **both** is NO-GO. Their value is that
each is a *different structural family* answering a *different* open question, so even two
NO-GOs sharply narrow where a deployable, all-weather, cost-surviving edge could still live on
this stack: after them, the live directions remaining are essentially (a) a PIT fundamental-
statements feed (quality), or (b) a borrow feed (distress short) -- both **data-capability
decisions**, not another hypothesis on the data we already have.
