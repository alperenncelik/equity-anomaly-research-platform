"""lowbeta/ — OFFLINE, dev-only backtest of the H1 hypothesis from
docs/research/hypothesis-proposals-2026-07.md: sector-neutral, ex-ante beta-neutral
Betting-Against-Beta (Black 1972; Frazzini & Pedersen 2014; Asness, Frazzini &
Pedersen 2014 for the within-industry form).

Like peadbt/ and statarb/, this package is NEVER imported by the live
scheduler/pipeline — it is a research harness run from scripts/. All pass/fail
thresholds are PRE-REGISTERED module constants in lowbeta.params, committed
BEFORE the first backtest run of the hypothesis (see params.py docstring for
the registration timestamp rule).
"""
