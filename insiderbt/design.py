"""insiderbt/design.py -- FROZEN design constants for the EXPLORATORY insider cluster-buy
event study.

*** THIS IS NOT A REGISTRATION. ***
This file is deliberately NOT named params.py. The insider arc is EXPLORATORY and OFF-LEDGER:
results/test_ledger.json stays at N=12, no DSR gate is evaluated, no GO/NO-GO is claimed, and
nothing here earns a family-test number. The constants are frozen for the SAME reason a
registered params.py is -- so a disappointing readout cannot be tuned away afterwards -- but the
study buys no registration credit and its verdict language is descriptive only.

WHAT IS BEING TESTED. The EDGAR coverage preflight (results/insider_coverage_preflight.json,
commit 392ee01) cleared both pre-declared floors: monthly P-buy breadth median 85 (floor 25) and
4042 non-overlapping cluster events (floor 150). Coverage is not edge. This study asks whether
the cluster-buy signal survives a realistic cost model -- and, primarily, whether it survives
POST-PUBLICATION DECAY. Insider buying is one of the most heavily published anomalies in the
literature, and this program has already watched the GP/profitability cross-section decay after
2020 (docs/research/edge-research-log.md exploratory addenda). The DECAY GATE below is the point
of the study, not a footnote.

CONVENTIONS ARE INHERITED FROM peadmc (C2), read and matched rather than reinvented:
pricing, ADV cost model, participation cap, gross cap, hedge mechanics and walk-forward geometry
all mirror peadmc/params.py + peadmc/costs.py + peadbt/walkforward.py. peadmc itself is FROZEN
and is imported READ-ONLY.
"""

from __future__ import annotations

# -- provenance / inputs -------------------------------------------------------
# NOTE: the task brief referred to data_cache/edgar_form345/. That path does not exist; the
# preflight (commit 392ee01) wrote its cache here, under data/ (already gitignored by "data/*").
# Using the real path; no re-download.
EDGAR_CACHE_DIR = "data/edgar_form345_cache"
UNIVERSE_SNAPSHOT_DIR = "data/universes"
UNIVERSE_TIERS = (1, 2)
WINDOW_START = "2015-01-01"
WINDOW_END = "2026-06-30"

# -- pricing (MATCHES peadmc.params.PRICE_ADJUSTMENT_PRIMARY) ------------------
PRICE_ADJUSTMENT = "total_return"
MARKET_TICKER = "SPY"
# Dedicated cache dir. surprise/'s dirs are NOT touched (a multi-day SUGP run may be in flight).
PRICE_CACHE_DIR = "data/insider_price_cache"

# -- signal (the preflight definition, unchanged) ------------------------------
CLUSTER_MIN_OWNERS = 2  # >= 2 DISTINCT reporting owners (by RPTOWNERCIK)
CLUSTER_WINDOW_DAYS = 30  # trade dates within this many days
# Non-overlapping per issuer: once a window fires, scanning resumes AFTER it.
#
# EVENT DATE -- ambiguity resolved BEFORE the run (brief: "the FILING date of the
# cluster-completing (second) buy -- the moment the cluster becomes publicly knowable"). Taken
# literally, the completing buy's own filing date can PRECEDE the first owner's filing date
# (filings are delinquent often enough to matter), which would let us trade on a buy that was not
# yet public. We therefore use the MAX filing date over the buys of the first two distinct owners
# -- the first date on which the cluster is actually knowable. Never earlier than the literal
# reading, so it cannot manufacture edge.
EVENT_DATE_RULE = "max_filing_date_of_first_two_distinct_owners"

# -- book (event-driven hedged LONG; peadmc conventions) -----------------------
CAPITAL = 100_000.0
NOTIONAL_PCT = 0.01  # per-name gross before the ADV participation cap
MAX_GROSS_EXPOSURE = 1.0  # per-side gross ceiling as a multiple of capital (fully invested)
HOLD_DAYS = 60  # single value; NO sweep (there are no free parameters in this study)
# Entry = the OPEN of the first trading day STRICTLY AFTER the event date. peadmc enters at the
# close because its signal is a close-anchored earnings event; here the brief fixes the open, and
# the live platform's default execution_mode is market_on_open, so the open is the faithful fill.
# EODHD serves a RAW open alongside an ADJUSTED close, so the open is put on the adjusted basis
# with that same bar's own ratio: adj_open = open * (adj_close / close). If any of the three is
# missing or non-positive the event is SKIPPED and counted -- never back-filled.
ENTRY_PRICE_RULE = "adjusted_open_next_trading_day"
# Marks and the exit fill use the ADJUSTED CLOSE (peadmc convention).
EXIT_PRICE_RULE = "adjusted_close_on_hold_day"

# -- ADV cost model (MATCHES peadmc/params.py exactly) -------------------------
ADV_WINDOW_DAYS = 21
ADV_PARTICIPATION_CAP = 0.10
HALF_SPREAD_BPS = {1: 5.0, 2: 15.0, 3: 40.0}
IMPACT_K_BPS = 10.0
COST_STRESS_MULT = 2.0  # the 2x stress column doubles the spread AND the impact k
# Realized-cost reality check (results/, 2026-07 execution addendum): measured one-way cost on
# our live GP fills was ~52 bps vs the ~15 bps the backtests assume -- roughly 3.4x. The 2x
# stress column is therefore NOT a worst case; it is disclosed as still optimistic.
REALIZED_VS_MODELLED_MULT_OBSERVED = 3.4

# -- walk-forward geometry (MATCHES peadmc/params.py) --------------------------
TRAIN_DAYS = 252
EMBARGO_DAYS = 5
TEST_DAYS = 126
STEP_DAYS = 126
# Entry-date fold attribution: an event belongs to the fold whose OOS block contains its ENTRY
# date, and its full hold is attributed there. There are NO free parameters, so the IS block
# selects NOTHING -- folds exist purely for OOS bookkeeping and to prove no look-ahead.
IS_SELECTS_NOTHING = True

# -- pre-declared readouts / floors (frozen; descriptive, no GO/NO-GO) ---------
# DECAY GATE (PRIMARY). Split by event ENTRY date. ">0" explicitly does NOT count.
DECAY_SPLIT_A_END = "2020-12-31"
DECAY_SPLIT_B_START = "2021-01-01"
DECAY_FLOOR_NET_SHARPE = 0.3  # required in BOTH halves
# The 2022 bear window as its own row (same leg peadmc/params.BEAR_LEGS uses).
BEAR_2022 = ("2022-01-03", "2022-10-14")
# CAR: hold-60 is the HEADLINE; the shorter horizons are a DIAGNOSTIC trajectory line only.
CAR_HEADLINE_HOLD = 60
CAR_DIAGNOSTIC_HOLDS = (5, 20, 40)
# Beta gate reported for comparability with the registered books (NOT a pass/fail bar here).
BETA_REPORT_ABS = 0.15
