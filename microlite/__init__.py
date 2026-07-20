"""microlite/ -- EXPLORATORY "microstructure-lite" probe on DAILY OHLCV.

Tests whether any microstructure-FLAVOURED signal computable from DAILY open/high/low/close/
volume (no minute data, no Polygon plan upgrade) survives realistic costs on 2015+. This is the
CHEAP gate that decides whether the full intraday build (months of infra + a recurring Polygon
plan upgrade -- see the 2026-07-18 capability correction in the edge-research log) is justified.

NOT a registered trial; no DSR / GO-NO-GO; ledger untouched (N stays 12). Reuses the durable/
guarded/resume-safe cache pattern (surprise/pricecache + surprise/fundcache), the dollar-/sector-
neutral quintile construction + aligned-beta convention (cashprof), and the REALISTIC ADV cost
model (peadmc.costs -- the model that killed EPS-PEAD); qualfactor/ and peadmc/ are never modified.

Three signals, each with a pre-declared direction: overnight tendency (LONG high-overnight),
short-term reversal (LONG losers), Amihud illiquidity (LONG illiquid). Costs are THE gate --
these are high-turnover relative to our quarterly factors, so only NET (post-ADV-cost)
performance counts.
"""
