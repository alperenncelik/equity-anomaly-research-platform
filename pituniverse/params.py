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
  disclosed approximation; its bias direction (CORRECTED 2026-07-03 -- the earlier note had
  shorts/longs reversed) must be stated PER BOOK when used:
    - BANKRUPTCY / collapse delisting (the survivorship-critical case): the final move to ~0
      is forgone, which UNDERSTATES the short's gain -> HURTS SHORTS (conservative for a
      short-loser book), and UNDERSTATES the long's loss -> FLATTERS LONGS.
    - ACQUISITION delisting: the last close ~ the deal price, so the exit is approximately
      fair for both sides.
    The distinct FLATTER risk for shorts is UNMODELED FINANCING: distressed-name borrow
    spikes far above a flat 50 bps, plus buy-in / no-locate. A short edge that leans on
    delisted names must survive the pre-registered borrow stress and be read gross of real
    distressed financing.
"""

from __future__ import annotations

# -- membership (fixed) --------------------------------------------------------
DV_WINDOW = 63  # trailing trading days for the median-dollar-volume rank
MIN_TRADING_DAYS = 63  # a name needs >= this many EOD days THROUGH Q, else excluded
INCLUDE_TYPES = ("common stock",)  # symbol-list Type values kept (case-insensitive)

# -- USD-clean / US-primary filter (AMENDMENT 2026-07-03, ruling A) -------------
# The Type-only rule admitted foreign / mis-scaled-price names that ranked above real
# mega-caps (validation on cached data: VJC = VietJet priced in VND ~122,333; KBC ~15,500;
# CDO ~21,113 -- all outranked AMZN). Metadata probe (results/eodhd_universe_probe.json +
# data/eodhd_symbols_us_full.json): Currency is uniformly "USD" (useless); a US-ISIN filter
# would drop ~11k legit delisted NASDAQ/NYSE names (no EODHD ISIN) and REINTRODUCE
# survivorship bias -- rejected. The filter is therefore EXCHANGE-based (survivorship-safe),
# with a narrow build-time price guard for residual no-ISIN mis-scaled names.
# EODHD superseded/reused-ticker duplicates ("*_old") are ALSO excluded (data integrity):
# they carry phantom/mis-dated data (e.g. COMP_old = Compass ranked #1 in 2015, years before
# its 2021 IPO). Applied in scripts/build_pit_universe.filtered_codes.
# FOREIGN-ADR EXCLUSION (ruling B, 2026-07-03): foreign-primary US listings identifiable from
# free metadata are excluded -- foreign ISIN (e.g. KDC=Canada) or a name marker
# (ADR|ADS|PLC|Sponsored: SBER, HSBA, JD), plus a curated set for US-ISIN foreign ADRs with no
# marker (KNOWN_FOREIGN_ADRS: DCM). RESIDUAL, disclosed: US-registered ADRs of foreign firms
# (BABA/PDD/NIO-class) carry US ISIN + Common Stock + Country=USA and even fundamentals
# CountryISO=US, so they are NOT distinguishable in EODHD's free metadata and remain; they do
# not appear in top-10 fingerprints. Extending the curated list is a research-scope choice.
MAJOR_US_EXCHANGES = ("NASDAQ", "NYSE", "NYSE MKT", "AMEX", "BATS", "NYSE ARCA")
# Build-time guard: a name-quarter whose trailing-window MEDIAN CLOSE exceeds this AND that
# has NO ISIN is treated as a foreign-currency-scale data error and dropped. ISIN-bearing
# names (US-registered BRK-A/NVR; Cayman/foreign-incorporated legit US listings) are exempt.
PRICE_SANITY_MAX = 5000.0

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
