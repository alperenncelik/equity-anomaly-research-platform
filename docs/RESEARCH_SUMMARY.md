# Edge research — executive summary

One-page verdict on a four-strategy systematic-edge search (2022-01-01 → 2026-06-30,
~455 US large-caps). Full narrative + evidence: [`edge-research-log.md`](edge-research-log.md);
every number traces to a committed JSON in [`../results/`](../results/).

## Verdict table

| strategy | pre-registered bars | headline result (net of costs) | verdict |
|---|---|---|---|
| **Pairs** — z-score reversion, 20 hand-picked pairs | Sharpe > 0.3 · PF > 1.05 · %pos > 60 · maxDD ≤ 25% | walk-forward **Sharpe −0.87**, PF 0.48, −2.0% (negative **in-sample too**) | **NO EDGE** |
| **Stat-arb** — PCA residual reversal, dollar-neutral | + gross Sharpe > 0.5 · maxDD ≤ 15% | walk-forward **net −0.99 / gross −0.72** Sharpe, 42% positive windows (IS folds collapsed OOS) | **NO-GO** (overfit) |
| **PEAD long** — signed EPS-surprise drift, diversified WF | + **must survive net of market** | unhedged **GO (Sharpe 1.14)** → hedged **−0.56** (+42% → −15%) | **NO-GO net of market** (bull beta) |
| **PEAD short** — negative-surprise names, SPY-hedged | + must survive net of market | bull-window OOS **GO (Sharpe 1.32)**, borrow-robust to ≥750 bps; but **−1.58 Sharpe in the 2022 bear**, filter salvage rejected | **GO but bull-conditional** — not all-weather |

**Bottom line: no validated all-weather deployable edge.** The only survivor net of market
(the short-hedged PEAD book) is real but **bull-conditional** and cannot be OOS-validated in
this sample (the walk-forward OOS contains no bear). The disciplined next step is a **new
pre-registered hypothesis**, walk-forward from scratch — not more tuning of the short book.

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
