"""resmom/ -- OFFLINE, dev-only backtest of the H2 hypothesis from
docs/research/hypothesis-proposals-2026-07.md: sector-neutral, dollar-neutral
IDIOSYNCRATIC (RESIDUAL) MOMENTUM (Blitz, Huij & Martens 2011; Gutierrez &
Pirinsky 2007; Grundy & Martin 2001).

Like lowbeta/, peadbt/ and statarb/, this package is NEVER imported by the
live scheduler/pipeline -- it is a research harness run from scripts/. All
pass/fail thresholds are PRE-REGISTERED module constants in resmom.params,
committed BEFORE the first backtest run of the hypothesis.
"""
