# New-hypothesis proposal memo — research committee, July 2026

**Status: PROPOSAL / pre-registration draft. No backtests have been run. No numbers in this
document are results; every figure is either a citation from published literature or a
pre-registered threshold.**

Scope: 2–3 new pre-registered strategy hypotheses to follow the completed edge-research
program (Pairs → NO EDGE · Stat-arb → NO-GO · PEAD long → bull beta · PEAD short → real but
bull-conditional, salvage rejected — see `edge-research-log.md` §1–§7). The binding gap is
an **all-weather, market-neutral mechanism**: the one genuine alpha found (short PEAD)
inverts when SPY is below its 200-day MA.

---

## 0. Data audit — what actually exists (verified in `connectors/`)

| Source | Verified available | Verified NOT available |
|---|---|---|
| Polygon (`polygon_connector.py`) | Adjusted daily **closes**, point-in-time via `get_closes_asof`; news headlines | Volume is in the raw aggs response (`bar["v"]`) but **discarded by the connector**; no open/high/low extracted; back-adjustment applies post-date splits (documented) |
| EODHD (`eodhd_connector.py`) | Earnings calendar: `actual_eps`, `consensus_eps`, `report_date`, `period_date`, `timing` (Before/AfterMarket), per-symbol history; fundamentals **snapshot**: `market_cap`, `profit_margin`, `pe_ratio`, `sector` | Revenue (None on the $59.99 plan); **point-in-time fundamentals history** (snapshot only → look-ahead + restatement hazard for any fundamental factor); analyst revisions; borrow/locate |
| FRED (`fred_connector.py`) | **Latest** observation of any series (VIXCLS, T10Y2Y, CFNAIMA3 in use) | Series **history** (connector hardcodes `limit=1`; additive fix is trivial) |

Consequences enforced below: no fundamental-statement factors (quality, accruals,
profitability) — the PIT problem makes them **unavailable-in-spirit** even though a
snapshot endpoint exists; no borrow-dependent short-heavy books as primary alpha; any
volume-based signal requires a small additive connector change first.

### Recommended additive infrastructure (independent of which hypothesis is chosen)

1. **Extract `v` (and `o`,`h`,`l`) in `_aggs_closes`** → a `get_bars_asof` alongside
   `get_closes_asof`. Unblocks the #1 open risk from §5 (capacity/ADV, currently
   "unavailable") for *every* strategy, past and future.
2. **FRED history method** (drop `limit=1`) → real point-in-time VIX instead of the
   realized-vol proxy used in §6.
3. **Formal purge/embargo in `generate_folds`** — the log itself flags that folds are
   calendar-contiguous. Pre-register a 5-trading-day embargo between IS end and OOS start
   for all new work.
4. **Check the Polygon plan's history depth before pre-registering any window.** Every
   all-weather verdict in the program is crippled by a one-bear (2022) sample. If the plan
   serves 2016+ or 2019+, pre-register the longest available window *before* the first
   run — that adds Q4-2018 and/or the 2020 crash as independent bear legs, one of which
   can sit in OOS. If only 2022+ is available, say so and accept the caveat.

### New pre-registered gates common to all hypotheses below (fixed now, before any run)

- Walk-forward OOS (stitched): **net Sharpe > 0.3 · PF > 1.05 · %positive windows > 60 ·
  maxDD ≤ 15%** (daily-rebalanced dollar-neutral books; tighter than the 25% event-book bar).
- **Aligned** point-in-time beta vs SPY: **|β| < 0.15** (using the §3 bug-fixed alignment,
  never `benchmark_comparison`'s positional zip).
- **Regime gate — the lesson of §6/§7, now a pre-registered PASS bar, not a post-hoc
  diagnostic:** on the full-period book (parameters as deployed), the **calendar-2022 bear
  leg (2022-01-03 → 2022-10-14) must show net Sharpe ≥ 0** for an *all-weather GO*;
  between −0.5 and 0 → labelled **conditional GO** (explicitly not all-weather); below
  −0.5 → **NO-GO**, no filter salvage attempted (per the §7 stopping-rule precedent).
- 5-day purge/embargo; parameter grid ≤ 8 combos, fixed in the module before the run;
  costs per `backtest/costs.CostModel` (5 bps slippage/side); shorts charged the disclosed
  50 bps borrow haircut + a 300 bps stress column reported alongside.
- Stopping rule: if the OOS verdict fails, one and only one pre-declared robustness table
  is reported (no sweep); the verdict is not revisited.

---

## H1 — Betting-Against-Beta (BAB), sector-neutral, ex-ante beta-neutral

**1. Economic thesis.** Leverage-constrained investors (mutual funds bound by benchmarks
and 100%-long mandates, retail, many institutions) cannot lever low-risk assets to reach
their return target, so they overweight high-beta stocks instead. This bids high-beta up
and leaves low-beta underpriced per unit of risk: the security market line is empirically
too flat. The mechanism is a **structural constraint, not a mispricing that arbitrageurs
can quickly remove** — the marginal holder of high-beta stock is constrained by mandate,
and benchmark-relative risk (tracking error) deters institutions from correcting it
(Baker–Bradley–Wurgler). Critically for the all-weather requirement: the constraint does
not invert in bears. If anything, bears *tighten* funding constraints; the historical
failure mode of BAB is sharp junk/high-beta *rallies*, not sustained downturns — the
mirror image of the short-PEAD failure mode, which is the diversification argument for
testing it here.

**2. Academic support.**
- Black (1972), *Capital Market Equilibrium with Restricted Borrowing*, JB; Black–Jensen–Scholes (1972) — the flat SML, documented before most readers of this memo were born; a 50+ year out-of-sample record since publication.
- Frazzini & Pedersen (2014), *Betting Against Beta*, JFE — formalizes the leverage-constraint mechanism; long-levered-low-beta / short-delevered-high-beta factor with high risk-adjusted returns across US equities (1926–2012), 19 international markets and other asset classes.
- Blitz & van Vliet (2007), *The Volatility Effect*, JPM; Ang–Hodrick–Xing–Zhang (2006), JF — the closely related low-vol/idio-vol anomaly.
- Asness, Frazzini & Pedersen (2014), *Low-Risk Investing Without Industry Bets*, FAJ — the effect survives (strengthens) **within industries**, which is exactly the sector-neutral construction proposed here.
- Baker, Bradley & Wurgler (2011), *Benchmarks as Limits to Arbitrage*, FAJ — why institutions don't arbitrage it away (benchmark-relative mandates).
- Honest counter-cite: Novy-Marx & Velikov (2022), *Betting Against Betting Against Beta*, JFE — much of BAB's paper performance comes from implementation choices (rank-weighting, unaccounted turnover in the levering scheme); net-of-cost alpha in liquid large caps is materially smaller. This is the paper our test is most likely to confirm.

Why it may still exist today: the constraint (leverage aversion, benchmark mandates) is
regulatory/behavioral and has not changed; the anomaly's returns post-publication are
diminished but the *within-industry, beta-neutral* form was never a high-capacity trade
that crowding fully closed, and its worst crowding losses (2016, 2020) were rally
episodes, after which spreads reset.

**3. Exact signal (available data only).** For each of the ~455 universe names on
rebalance date d (point-in-time, `get_closes_asof`): β̂ᵢ = cov(rᵢ, r_SPY)/var(r_SPY) on
trailing 252 daily returns, then Vasicek/FP shrinkage β*ᵢ = 0.6·β̂ᵢ + 0.4·1.0. Sector =
EODHD fundamentals `sector` (snapshot, disclosed caveat: not PIT — acceptable because GICS
sector changes are rare; names with `sector=None` excluded). No other data needed.

**4. Portfolio construction.** Within each sector, rank by β*; **long the bottom quintile,
short the top quintile**, equal-weighted within legs, per-name cap 1% of capital. Scale
legs to **ex-ante beta neutrality**: long-leg notional × (1/β_L), short-leg × (1/β_H)
where β_L, β_H are leg-average shrunk betas (FP construction) — the book is *beta*-neutral,
deliberately not dollar-neutral. Gross cap 2.0×. Rebalance every 21 trading days.
Sector-neutral by construction (ranks within sector); market-neutral ex-ante via the beta
scaling, verified ex-post against the |β| < 0.15 gate. Risk controls: existing
`risk/rule_engine` caps; shorts charged 50 bps borrow (these are liquid large caps — the
HTB tail risk of PEAD-short does not apply; a 300 bps stress column reported anyway).

**5. Validation plan.** New additive `lowbeta/` package mirroring `statarb/` (panel engine
exists to adapt): walk-forward train 252 / test 126 / step 126 over the longest available
Polygon window (pre-registered after the plan-depth check, before any run), 5-day embargo.
Grid (fixed, 4 combos): beta window {126, 252} × leg width {quintile, tercile}. IS picks by
net Sharpe; OOS judged on the stitched curve; regime gate on the full-period book (nothing
is fitted — the deployed rule is parameter-fixed after the WF). Anti-cherry-pick control:
report the same book **without** sector neutrality and **without** beta scaling as labelled
diagnostics only (not selectable).

**6. Pre-registered success criteria.** The common gates above, verbatim. Additionally:
turnover-adjusted — net Sharpe must survive doubling the slippage assumption to 10 bps
(monthly-rebalance books should be insensitive; if this flips the verdict, the edge is
microstructure noise). No other thresholds; no re-runs after the verdict.

**7. Biggest failure mode.** **Crowded-out flat alpha in this universe.** Liquid US
large caps post-2015 are exactly where low-risk products (minimum-volatility ETFs, etc.)
concentrated; Novy-Marx–Velikov suggests the net alpha there may now be ≈ 0. The likely
result is not a blow-up but a drift-less PF ≈ 1.0 NO-GO. Secondary: ex-ante beta neutrality
failing ex-post in a mega-cap-led rally (2023–25 style), leaving the book effectively
short-market precisely when SPY rips — this is measurable and the |β| gate will catch it.

---

## H2 — Idiosyncratic (residual) momentum, sector- and market-residualized

**1. Economic thesis.** Investors underreact to **firm-specific** information: it diffuses
gradually (Hong–Stein), and anchoring/limited attention delay full incorporation. The
program's own data supports the *mechanism*: §4's event-level market-adjusted CAR for
negative surprises (+1.35%, t ≈ 5.0) is direct in-house evidence that idiosyncratic
underreaction exists in this exact universe/period. The failure of the short-PEAD *book*
was not a failure of the drift — it was factor exposure (a short-side book squeezed in
bears). Residual momentum generalizes the same underreaction beyond earnings dates while
**stripping the factor exposure that caused both prior failures**: raw momentum crashes
(Daniel–Moskowitz) come from the beta/factor component of the signal, not the residual;
residualizing removes precisely the crash-prone, regime-conditional part. That is a
plausible all-weather claim: the anomaly is a slow-moving information friction that does
not obviously invert in bears once market/sector exposure is removed.

Distinction from what's ruled out — stated explicitly. (a) The NO-GO stat-arb was
**short-horizon residual *reversal*** (days); this is **12-month residual *continuation***
(monthly) — opposite sign, ~20× the horizon, different mechanism (underreaction vs
liquidity provision). The reversal NO-GO neither implies nor contradicts this. (b) The
project ban on "generic momentum overlays" targets time-series trend filters (like the §7
200-MA); this is a **cross-sectional, residualized factor as the primary alpha**, the form
run institutionally (AQR, Robeco), not an overlay.

**2. Academic support.**
- Jegadeesh & Titman (1993), JF — cross-sectional momentum baseline.
- Grundy & Martin (2001), RFS — hedging the time-varying factor exposure of momentum roughly doubles risk-adjusted returns; the residual is where the alpha lives.
- Gutierrez & Pirinsky (2007), JFE — residual momentum is stronger and *longer-lived* than total-return momentum.
- Blitz, Huij & Martens (2011), *Residual Momentum*, J. Empirical Finance — the direct template: momentum on FF-residualized returns, scaled by residual vol; roughly double the Sharpe of raw momentum with far smaller crashes and less regime/beta dependence.
- Blitz, Hanauer & Vidojevic (2020) — idiosyncratic momentum survives internationally and post-publication, and is distinct from the standard momentum factor.
- Daniel & Moskowitz (2016), *Momentum Crashes*, JFE — why raw momentum is NOT all-weather; the residualization here is specifically the published mitigation.

Why it may survive today: standard momentum is heavily arbitraged, but the *residual*
variant has lower capacity-crowding overlap (it doesn't load on the crowded UMD factor),
and the friction (gradual diffusion of firm-specific news) is behavioral, not a constraint
that disappeared.

**3. Exact signal (available data only).** Monthly, point-in-time: for each name, regress
trailing 252 daily returns on (i) SPY returns and (ii) an equal-weight **sector index built
from the universe itself** (EODHD sector snapshot; same disclosed caveat as H1). Signal =
sum of daily residuals over months t−12 … t−2 (skip the most recent month, standard),
divided by the std-dev of the residuals over the same window (Blitz et al.'s scaling).
Closes only; no unavailable data. SPY closes already used throughout the program.

**4. Portfolio construction.** Within each sector, rank by the scaled residual-momentum
score; **long top quintile / short bottom quintile**, equal-weighted, per-name cap 1%,
dollar-neutral by leg, gross 2.0×, rebalance every 21 trading days. Sector-neutral by
within-sector ranking; market-neutral because the signal is residual *and* the book is
dollar-neutral (ex-post |β| < 0.15 gate still applies). Shorts: 50 bps borrow haircut +
300 bps stress column (short leg = large-cap losers — borrow generally available, but the
PEAD-short experience says stress it anyway).

**5. Validation plan.** Additive `resmom/` package; reuse `statarb/data_panel.py` and the
fold machinery with the new 5-day embargo. Walk-forward train 252 / test 126 / step 126
over the longest pre-registered window. Grid (fixed, 4 combos): formation {12−2, 6−1
months} × leg width {quintile, tercile}. Regime gate on the full-period fixed-parameter
book as in H1. Pre-declared diagnostic (reported, never selected on): the same book on
**raw** (non-residualized) momentum, to verify the residualization is doing the claimed
work — if raw beats residual, the thesis is wrong even if the bars pass.

**6. Pre-registered success criteria.** Common gates, verbatim, plus: the **worst single
month** of the stitched OOS curve must be > −8% (a momentum-crash tripwire — one crash
month erasing the edge means the residualization failed its purpose, regardless of the
average). No other thresholds.

**7. Biggest failure mode.** **Statistical power.** A monthly-horizon signal over ≈ 4.5
years is ~54 non-overlapping observations; a true Sharpe-0.5 process fails the Sharpe-0.3
bar by luck alone with high probability, and one sharp reversal episode (Jan-2023-style
loser rally sits inside the OOS) can dominate the verdict. The realistic outcome is
"indistinguishable from zero," which per program discipline is a NO-GO even if the point
estimate is positive. (This is exactly why the plan-depth check in §0 matters — every
extra year roughly linearly increases the power of this test.)

---

## H3 — Earnings-announcement premium (EAP): long imminent announcers, hedged

**1. Economic thesis.** Firms earn abnormal returns **through** their scheduled earnings
announcements. Two non-exclusive mechanisms: (i) a *risk premium* — announcement days
concentrate firm and macro-relevant uncertainty, and holders must be compensated
(Savor–Wilson: announcement-day returns behave like compensation for systematic risk);
(ii) *attention-driven buying* pressure into known events (Frazzini–Lamont). Mechanism (i)
is the all-weather appeal: a risk premium is paid for bearing event risk in bears as well
as bulls — unlike a mispricing-drift, it has no obvious sign-inversion regime. The
construction is unconditional on the surprise (entry is *before* the announcement), so it
is structurally disjoint from PEAD, which trades the post-announcement response.

**2. Academic support.** Beaver (1968, JAR) — the original documentation.
Frazzini & Lamont (2007, NBER WP) — the premium is large, concentrated in expected
announcers, linked to volume/attention. Savor & Wilson (2016, JFE) — announcement risk is
priced; the premium survives controls. Barber, De George, Lehavy & Trueman (2013, JFE) —
holds internationally. Caveat from the same literature: the premium is strongest in
**small, high-limits-to-arbitrage names** — a red flag for this 455-large-cap universe.

**3. Exact signal (available data only).** From EODHD per-symbol earnings history
(`report_date`, `timing`): enter long at the close 3 trading days before the announcement
entry index (reusing `peadbt/events.entry_index` semantics), exit at the first
post-announcement close (BeforeMarket → report-date close; AfterMarket → next close).
**Disclosed structural caveat: `report_date` is the *realized* date.** In reality firms
pre-announce their reporting date weeks ahead, so a T−3 entry is *plausibly* implementable
live — but with this feed the backtest cannot verify what was known at T−3, and EODHD may
backfill/revise dates. This is a permanent, untestable look-ahead exposure of the
hypothesis on this data; it can be bounded (drop events whose report_date deviates > 10
business days from the same fiscal quarter's prior-year lag) but not eliminated.

**4. Portfolio construction.** Long every qualifying announcer in the window,
`--notional-pct 0.01` diversified sizing (the validated §3/§4 scheme); hedge each position
with a beta-1 SPY short (aligned-beta method). Sector neutrality is not natural here
(announcements cluster by sector in earnings season); mitigate with a per-sector cap of
25% of gross. Long-only-plus-hedge → no borrow issues on the alpha leg.

**5. Validation plan.** Additive `eapbt/` reusing the `peadbt/` engine nearly unchanged
(same event loop, entry shifted to T−3, no surprise gate). Walk-forward train 252 / test
126 / step 126, 5-day embargo, entry-date fold attribution. Grid (fixed, 4 combos): entry
{T−3, T−5} × exit {T+1, T+3}. Regime gate as above — earnings seasons occur in every
regime, so the 2022 bear leg contains a full event sample (unlike a monthly factor, power
in the bear bucket is decent: ~450 names × 3 quarters).

**6. Pre-registered success criteria.** Common gates, verbatim, plus: the verdict must
survive the date-integrity bound (excluding events with anomalous report-date shifts as
defined in §3 above, pre-declared, one run, reported alongside the headline — if
exclusion flips GO→NO-GO, the verdict is NO-GO).

**7. Biggest failure mode.** **Date-data integrity.** If EODHD report dates are even
partially backfilled from post-announcement corrections, the T−3 entry embeds unmeasurable
look-ahead, and no in-platform test can rule it out — the strategy could pass every bar
and still be untradeable. Second: the literature itself says the premium lives in small
caps; in liquid large caps it is plausibly fully arbitraged (options market makers price
announcement risk explicitly).

---

## Considered and rejected before proposal (data or mechanism grounds)

- **Quality / profitability / accruals factors** (Novy-Marx 2013; Sloan 1996): strongest
  all-weather literature of all, but requires **point-in-time fundamental statements**;
  the EODHD connector exposes a current snapshot only → restatement/look-ahead hazard the
  no-fabrication rule cannot tolerate. *Unavailable.* (Revisit if a PIT fundamentals feed
  is ever added — this would be the committee's first choice with proper data.)
- **Short-term reversal, industry- or factor-neutral** (Lehmann 1990; Jegadeesh 1990;
  Da–Liu–Schaumburg 2014): §2 already showed daily residual reversal in this universe is
  gone. Adjacent re-tread; rejected.
- **Cross-sectional seasonality** (Heston–Sadka 2008): feasible with closes, but the
  mechanism is thin and the overfitting surface is enormous. Rejected.
- **Overnight/intraday decomposition** (Lou–Polk–Skouras 2019): needs open prices
  (additive) *and* open-auction execution the platform doesn't model; execution-cost
  reality would dominate. Rejected for now.
- **MAX / lottery-demand short** (Bali–Cakici–Whitelaw 2011): same squeeze-in-bears
  profile as the short-PEAD book — the exact failure mode just documented. Rejected.

---

## Self-critique — scoring (1–5, 5 = best; complexity 5 = simplest; overfit-risk 5 = lowest risk)

| Criterion | H1 BAB | H2 Residual momentum | H3 EAP |
|---|---|---|---|
| Economic plausibility | **4** — structural constraint, doesn't invert in bears | 4 — behavioral friction + in-house CAR evidence for the mechanism | 3 — risk-premium story credible, but attention channel weak in large caps |
| Literature support | **5** — 50+ yrs, multi-asset, within-industry variant published | 4 — solid, replicated, but younger and thinner | 4 — old and replicated, but adverse (small-cap concentration) for our universe |
| Data availability | **5** — closes only | **5** — closes only | 3 — dates exist, but ex-ante knowability is untestable on this feed |
| Implementation complexity | 4 — panel engine adaptation, simple math | 3 — residualization pipeline + monthly panel | **4** — `peadbt/` engine nearly as-is |
| Overfitting risk | **4** — parameter-light, 4-combo grid | 3 — formation/skip/holding choices lurk even with a fixed grid | 4 — near parameter-free |
| P(survives honest walk-forward) | 3 — real risk the large-cap alpha is crowded to ≈ 0 | 3 — power-limited; one reversal month can kill it | 2 — crowding + date integrity |
| **Total** | **25** | 22 | 20 |

**Ranking: H1 (BAB) > H2 (residual momentum) > H3 (EAP).**

**Rejected: H3 (EAP).** Not because the premium isn't real in the literature, but because
this platform cannot test it honestly: the realized-`report_date` feed makes the T−3 entry
carry an unmeasurable look-ahead that no amount of walk-forward discipline repairs, and the
same literature that motivates it locates the premium in small caps we don't trade. A
hypothesis whose most likely GO would be untrustworthy is worse than one whose most likely
outcome is an honest NO-GO. Dropped.

**Recommendation.** Take **H1 and H2 forward, H1 first**. They are complementary by
design: H1's historical failure mode (sharp high-beta rallies) and H2's (loser-reversal
crashes) are different regimes from each other *and* from the short-PEAD failure (bear
squeezes). Both use only verified data (closes + sector snapshot). Before either run:
(1) check Polygon history depth and pre-register the longest window; (2) land the embargo
change; (3) land `get_bars_asof` volume extraction so capacity is finally measurable for
whichever book survives.

Honest prior, stated for the record: given this universe (liquid US large caps), this
sample (one usable bear), and the program's base rate (0 all-weather survivors in 4
attempts), the most probable outcome for **both** hypotheses is NO-GO. The value of running
them is that each is a *different structural family* (constraint-based risk premium;
residualized behavioral drift), so even two NO-GOs meaningfully narrow where any edge on
this stack could still live.
