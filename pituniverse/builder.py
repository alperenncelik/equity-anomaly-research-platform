"""pituniverse/builder.py -- PURE, network-free construction of PIT universe snapshots +
manifest rows from symbol-list rows and an injected price lookup. The network-heavy part
(fetching EOD for every candidate) is SEPARATE (a later, fetch-gated phase supplies the
price_lookup); everything here is deterministic and unit-tested with fake data.

Snapshot for quarter end Q uses ONLY bars dated <= Q (PIT by construction): appending
post-Q data cannot change the Q snapshot. Native floats / JSON-safe. No fabrication: a name
without >= MIN_TRADING_DAYS usable bars through Q is EXCLUDED, never guessed.
"""

from __future__ import annotations

import json
import os
import statistics
from collections import Counter
from typing import Callable, Iterable, Optional

from pituniverse.params import (
    DV_WINDOW,
    INCLUDE_TYPES,
    MAJOR_US_EXCHANGES,
    MANIFEST_PATH,
    MIN_TRADING_DAYS,
    PRICE_SANITY_MAX,
    SNAPSHOT_DIR,
    TIER1_MAX,
    TIER2_MAX,
    TIER3_MAX,
)

# A price lookup maps a symbol Code -> iterable of bar dicts {date, close, volume} (any
# order, any span; the builder filters to <= quarter_end). Missing -> [].
PriceLookup = Callable[[str], Iterable[dict]]


def is_included_type(type_str: Optional[str]) -> bool:
    """True iff the symbol-list Type is a kept type (case-insensitive). See params:
    Type-only exclusion; ADRs (typed 'Common Stock') remain by design."""
    return str(type_str or "").strip().lower() in INCLUDE_TYPES


def include_symbol(row: dict) -> bool:
    """Metadata membership filter (ruling A): Type is common stock AND the listing is on a
    MAJOR US exchange. Drops OTC/PINK/grey junk and foreign 'US'-bucket names; keeps delisted
    major-exchange names (survivorship-safe) regardless of ISIN presence."""
    if str(row.get("Type") or row.get("type") or "").strip().lower() not in INCLUDE_TYPES:
        return False
    return str(row.get("Exchange") or row.get("exchange") or "") in MAJOR_US_EXCHANGES


def passes_price_sanity(
    median_close: Optional[float], has_isin: bool, price_max: float = PRICE_SANITY_MAX
) -> bool:
    """Build-time guard: False for a foreign-currency-scale data error -- a median close
    above price_max with NO ISIN. ISIN-bearing names are exempt (legit high-price US names
    have US ISINs; Cayman/foreign-incorporated legit names carry foreign ISINs)."""
    if median_close is None or has_isin:
        return True
    return median_close <= price_max


def eligible_dollar_volume(bars: Iterable[dict], quarter_end: str) -> Optional[float]:
    """Trailing DV_WINDOW-day MEDIAN dollar volume (close x volume) using ONLY bars dated
    <= quarter_end. Returns None if fewer than MIN_TRADING_DAYS usable bars through Q."""
    rows = []
    for b in bars:
        d = b.get("date")
        c = b.get("close")
        v = b.get("volume")
        if d is None or c is None or v is None:
            continue
        if str(d) <= quarter_end:
            rows.append((str(d), float(c), float(v)))
    if len(rows) < MIN_TRADING_DAYS:
        return None
    rows.sort(key=lambda r: r[0])
    window = rows[-DV_WINDOW:]
    return float(statistics.median(c * v for _, c, v in window))


def tier_for_rank(rank: int) -> Optional[int]:
    """1..TIER1_MAX -> 1; ..TIER2_MAX -> 2; ..TIER3_MAX -> 3; beyond -> None (dropped)."""
    if rank <= TIER1_MAX:
        return 1
    if rank <= TIER2_MAX:
        return 2
    if rank <= TIER3_MAX:
        return 3
    return None


def rank_and_tier(entries: list[tuple[str, float, bool]]) -> list[dict]:
    """entries: (code, dollar_volume, delisted). Sort by dollar volume DESC, ties by code
    ASC (deterministic); assign rank 1..N and tier; drop ranks beyond TIER3_MAX."""
    ordered = sorted(entries, key=lambda e: (-e[1], e[0]))
    out: list[dict] = []
    for i, (code, dv, delisted) in enumerate(ordered, start=1):
        tier = tier_for_rank(i)
        if tier is None:
            break
        out.append(
            {
                "code": code,
                "rank": i,
                "tier": tier,
                "dollar_volume": float(dv),
                "delisted": bool(delisted),
            }
        )
    return out


def build_snapshot(
    quarter_end: str, symbol_rows: Iterable[dict], price_lookup: PriceLookup
) -> dict:
    """PIT universe snapshot for calendar quarter end `quarter_end` (ISO date). symbol_rows:
    dicts with Code, Type, and a `delisted` bool. Only common-stock types with >=
    MIN_TRADING_DAYS bars through Q are ranked. Effective for the FOLLOWING quarter."""
    entries: list[tuple[str, float, bool]] = []
    for row in symbol_rows:
        if not is_included_type(row.get("Type") or row.get("type")):
            continue
        code = row.get("Code") or row.get("code")
        if not code:
            continue
        dv = eligible_dollar_volume(price_lookup(code) or [], quarter_end)
        if dv is None:
            continue
        entries.append((str(code), dv, bool(row.get("delisted"))))
    members = rank_and_tier(entries)
    return {
        "quarter_end": quarter_end,
        "effective_for_quarter_start": next_quarter_start(quarter_end),
        "n_candidates_ranked": len(members),
        "members": members,
    }


def price_lookup_from_window(window: list) -> PriceLookup:
    """Build a price_lookup from a trailing window of market days. `window` is a list of
    (date_iso, {code: {"close": float, "volume": float}}) for consecutive trading days.
    Returns lookup(code) -> [{date, close, volume}] over the window.

    RECENCY by construction: when the window is the 63 market days ending at Q, a name that
    stopped trading before the window yields < MIN_TRADING_DAYS bars and is excluded by
    build_snapshot -- so stale-delisted names never rank on old volume. Pure; deterministic.
    """
    from collections import defaultdict

    per_code: dict[str, list[dict]] = defaultdict(list)
    for d, day in window:
        for code, cv in day.items():
            per_code[code].append({"date": d, "close": cv.get("close"), "volume": cv.get("volume")})
    return lambda code: per_code.get(code, [])


def churn(cur_codes: Iterable[str], prev_codes: Iterable[str]) -> dict:
    cur, prev = set(cur_codes), set(prev_codes)
    return {"added": len(cur - prev), "removed": len(prev - cur), "retained": len(cur & prev)}


def manifest_row(snapshot: dict, prev_snapshot: Optional[dict] = None) -> dict:
    """Per-quarter fingerprint row: counts per tier, delisted-included count, churn vs the
    prior quarter, and the top-10 codes by rank (a sanity fingerprint)."""
    members = snapshot["members"]
    by_tier = Counter(m["tier"] for m in members)
    row = {
        "quarter_end": snapshot["quarter_end"],
        "counts_per_tier": {f"tier{t}": int(by_tier.get(t, 0)) for t in (1, 2, 3)},
        "n_ranked": len(members),
        "n_delisted_included": int(sum(1 for m in members if m["delisted"])),
        "top10_by_rank": [m["code"] for m in sorted(members, key=lambda m: m["rank"])[:10]],
    }
    if prev_snapshot is not None:
        row["churn_vs_prior"] = churn(
            [m["code"] for m in members], [m["code"] for m in prev_snapshot["members"]]
        )
    return row


# -- calendar helpers ----------------------------------------------------------


def next_quarter_start(quarter_end: str) -> str:
    """First day of the quarter AFTER the one ending at `quarter_end` (an ISO quarter-end
    date like 2020-03-31). Deterministic; no clock access."""
    y, m, _ = (int(x) for x in str(quarter_end).split("-"))
    starts = {3: (y, 4, 1), 6: (y, 7, 1), 9: (y, 10, 1), 12: (y + 1, 1, 1)}
    yy, mm, dd = starts[m]
    return f"{yy:04d}-{mm:02d}-{dd:02d}"


def quarter_ends(start_year: int, end_date: str) -> list[str]:
    """Calendar quarter-end ISO dates from start_year Q1 through the last quarter end <=
    end_date. Deterministic; input-driven (no clock)."""
    ends = []
    y = start_year
    ey = int(str(end_date)[:4]) + 1
    while y <= ey:
        for mm, dd in ((3, 31), (6, 30), (9, 30), (12, 31)):
            qe = f"{y:04d}-{mm:02d}-{dd:02d}"
            if qe <= str(end_date):
                ends.append(qe)
        y += 1
    return ends


# -- writers -------------------------------------------------------------------


def write_snapshot(snapshot: dict, snapshot_dir: str = SNAPSHOT_DIR) -> str:
    os.makedirs(snapshot_dir, exist_ok=True)
    path = os.path.join(snapshot_dir, f"{snapshot['quarter_end']}.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(snapshot, fh, indent=1)
    os.replace(tmp, path)
    return path


def write_manifest(rows: list[dict], meta: dict, manifest_path: str = MANIFEST_PATH) -> str:
    os.makedirs(os.path.dirname(manifest_path) or ".", exist_ok=True)
    payload = {**meta, "n_quarters": len(rows), "quarters": rows}
    tmp = manifest_path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh, indent=1)
    os.replace(tmp, manifest_path)
    return manifest_path
