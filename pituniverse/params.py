"""pituniverse/params.py -- PRE-REGISTERED design constants for the point-in-time (PIT)
investable-universe builder. Committed BEFORE the first real build.

REGISTRATION RULE (the point of this file): every constant below is fixed at commit time.
The universe definition is infrastructure, not a tunable knob of any strategy; changing a
constant after seeing a strategy result would be look-ahead by the back door. If a constant
must change for a correctness reason, the change is committed with the reason and both
values recorded.

MEMBERSHIP RULE (fixed):
  At each calendar quarter end Q, rank all US COMMON STOCKS (delisted included; ETFs, funds,
  ADRs-where-typed, preferred, warrants, units, notes, indices, bonds excluded BY SYMBOL-LIST
  TYPE) that have >= MIN_TRADING_DAYS trading days of EOD data THROUGH Q, by TRAILING
  DV_WINDOW-day MEDIAN DOLLAR VOLUME (close x volume from the EODHD eod endpoint -- PIT by
  construction, no fundamentals needed). Rank 1 = highest dollar volume.

  The universe EFFECTIVE for quarter Q+1 uses ONLY data through Q end (no look-ahead): the
  snapshot dated Q is applied to the following quarter.

TIERS (by rank; fixed):
  tier1 = ranks 1..500, tier2 = 501..1500, tier3 = 1501..3000. Ranks beyond TIER3_MAX are
  dropped from the snapshot.

TIE-BREAK / ORDERING (fixed, for determinism): sort by dollar volume DESCENDING, ties broken
  by symbol Code ASCENDING. Fully deterministic; no dependence on input order.

ADR CAVEAT (disclosed, ruling of this sprint): the EODHD symbol-list `Type` field has no
  distinct ADR value -- US-listed ADRs are typed "Common Stock" and therefore REMAIN in the
  pool. Type-only exclusion removes ETF/FUND/Mutual Fund/Preferred/Warrant/Unit/Notes/Index/
  Bond; it cannot isolate ADRs. Liquid US-listed ADRs will appear in the tiers; this is a
  disclosed approximation, not a defect.

DELISTING RULE FOR FUTURE BACKTESTS (declared NOW, applied later): a position whose name
  delists mid-hold EXITS AT THE LAST AVAILABLE CLOSE. Delisting proceeds (liquidation value,
  merger cash, bankruptcy recovery) are UNAVAILABLE and are NEVER fabricated. This is a
  disclosed approximation; its bias direction must be stated PER BOOK when used:
    - it FLATTERS SHORTS (a short that should ride a name to ~0 is closed early at the last
      print, forgoing the final decline);
    - it HURTS LONGS (a long is marked out at the last print with no recovery/merger premium).
"""

from __future__ import annotations

# -- membership (fixed) --------------------------------------------------------
DV_WINDOW = 63  # trailing trading days for the median-dollar-volume rank
MIN_TRADING_DAYS = 63  # a name needs >= this many EOD days THROUGH Q, else excluded
INCLUDE_TYPES = ("common stock",)  # symbol-list Type values kept (case-insensitive)

# -- tiers by rank (fixed) -----------------------------------------------------
TIER1_MAX = 500  # ranks 1..500
TIER2_MAX = 1500  # ranks 501..1500
TIER3_MAX = 3000  # ranks 1501..3000; beyond this dropped from the snapshot

# -- rebalance geometry (fixed) ------------------------------------------------
REBALANCE = "calendar_quarter_end"  # snapshots dated Q; effective for quarter Q+1

# -- output layout (fixed) -----------------------------------------------------
SNAPSHOT_DIR = "data/universes"  # data/universes/{quarter_end}.json
MANIFEST_PATH = "results/universe_manifest.json"

# -- provenance (informational; measured by scripts/probe_eodhd_universe.py) ---
# US symbol list: 51,645 active + 58,321 delisted = 50,379 common stock combined
# (results/eodhd_universe_probe.json, 2026-07-03). Historical market cap is entitled but
# NOT used: dollar volume is PIT by construction and needs no per-name fundamentals fetch.
