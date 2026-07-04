# PIT investable universe

The six-family edge search (sections 1-11) is closed with zero survivors on the
current-name large-cap population. The next phase expands **where** an edge can live by
testing on a **point-in-time (PIT) investable universe** that includes delisted names --
removing the survivorship bias baked into a current-name list. This doc is the
methodology; the builder is `pituniverse/` (params pre-registered in
[`../pituniverse/params.py`](../../pituniverse/params.py)).

## Membership rule

At each calendar **quarter end Q**, rank every **US common stock** (delisted included) that
has **>= 63 trading days** of EOD data **through Q** by its **trailing 63-day median dollar
volume** (`close x volume` from the EODHD `eod` endpoint). Rank 1 = highest dollar volume.

- **PIT by construction:** the snapshot dated Q uses only data with date `<= Q`, and is
  **effective for the following quarter (Q+1)**. Appending later data cannot change a past
  snapshot (unit-tested).
- **Dollar volume, not market cap:** dollar volume needs no per-name fundamentals and is
  PIT by construction. (A historical market-cap endpoint is entitled on the plan but is
  deliberately unused.)
- **Deterministic:** ties in dollar volume break by symbol code ascending.

## Tiers (by rank)

| tier | ranks |
|---|---|
| tier1 | 1 .. 500 |
| tier2 | 501 .. 1500 |
| tier3 | 1501 .. 3000 |

Ranks beyond 3000 are dropped from the snapshot.

## Type exclusion

The EODHD symbol-list `Type` field cleanly excludes `ETF / FUND / Mutual Fund / Preferred
Stock / Warrant / Unit / Notes / Index / Bond`. Probe: 51,645 active + 58,321 delisted US
symbols; **50,379 common stock** combined (`results/eodhd_universe_probe.json`).

## Delisting rule for future backtests (declared now)

A position whose name **delists mid-hold exits at the last available close**. Delisting
proceeds (liquidation, merger cash, bankruptcy recovery) are **unavailable and never
fabricated**. This is a disclosed approximation; its **bias direction must be stated per
book**: it **flatters shorts** (a short that should ride a name toward zero is closed early
at the last print) and **hurts longs** (a long is marked out with no recovery/merger
premium).

## Known approximations

- **ADRs remain.** `Type` has no distinct ADR value -- US-listed ADRs are typed
  "Common Stock" and stay in the pool. Disclosed, not corrected.
- **Ticker reuse.** A delisted code can be reused later (e.g. BBBY shows rows past its
  bankruptcy); snapshots key on point-in-time listing status, and the delisted-vs-active
  origin is carried per name.
- **Delisting proceeds** unmodeled (see rule above).

## Status

Infrastructure only. `results/universe_manifest.json` is a schema **stub**: the real
per-quarter snapshots (`data/universes/{Q}.json`) and populated manifest are produced in a
later, separately registered phase, because ranking ~50k common stocks needs a one-time
universe-wide EOD download (~50k API calls, gated on confirmation). No strategy work runs
until then, and any future verdict is subject to the DSR rule ([`dsr-rule.md`](dsr-rule.md)).
