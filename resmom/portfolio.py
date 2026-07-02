"""resmom/portfolio.py -- PURE target-weight construction for the H2 book.

Within each sector (>= MIN_SECTOR_NAMES eligible names), rank by residual-
momentum score: TOP 1/n_buckets -> LONG candidates, BOTTOM 1/n_buckets ->
SHORT candidates (same count per side within a sector, so the book is
sector-balanced by name count). Legs are equal-weighted and DOLLAR-NEUTRAL:

    each leg's gross = GROSS_TARGET / 2

(this is the deliberate difference from lowbeta/: no beta scaling; market
neutrality is claimed via residualization + dollar neutrality and verified
ex-post against the pre-registered |beta| gate). PER_NAME_CAP is applied
AFTER scaling and excess is dropped (never renormalized): conservative
under-gross rather than silent concentration.

Pure function: dict in, dict out. No IO, no look-ahead, no fabrication --
names with NaN score or unknown sector are simply excluded.
"""

from __future__ import annotations

import math

from resmom.params import GROSS_TARGET, MIN_SECTOR_NAMES, PER_NAME_CAP


def target_weights(
    scores: dict[str, float],
    sectors: dict[str, str | None],
    n_buckets: int,
    gross_target: float = GROSS_TARGET,
    per_name_cap: float = PER_NAME_CAP,
    min_sector_names: int = MIN_SECTOR_NAMES,
) -> dict[str, float]:
    """Signed target weights (fraction of capital) keyed by ticker.

    scores: residual-momentum score per ticker (NaN/None -> excluded).
    sectors: sector label per ticker (None/'Unknown' -> excluded).
    Returns {} when no sector can form both buckets.
    """
    if n_buckets < 2:
        raise ValueError("n_buckets must be >= 2")

    by_sector: dict[str, list[tuple[str, float]]] = {}
    for tk, sc in scores.items():
        if sc is None or not math.isfinite(float(sc)):
            continue
        sec = sectors.get(tk)
        if not sec or sec == "Unknown":
            continue
        by_sector.setdefault(str(sec), []).append((tk, float(sc)))

    longs: list[str] = []
    shorts: list[str] = []
    for sec, names in by_sector.items():
        if len(names) < max(min_sector_names, n_buckets):
            continue
        names.sort(key=lambda kv: (kv[1], kv[0]))  # score asc; ticker tie-break
        k = max(1, len(names) // n_buckets)
        shorts.extend(tk for tk, _ in names[:k])  # lowest score -> SHORT
        longs.extend(tk for tk, _ in names[-k:])  # highest score -> LONG

    if not longs or not shorts:
        return {}

    w_long = (gross_target / 2.0) / len(longs)
    w_short = (gross_target / 2.0) / len(shorts)

    out: dict[str, float] = {}
    for tk in longs:
        out[tk] = float(min(w_long, per_name_cap))
    for tk in shorts:
        # long and short buckets are disjoint within a sector by construction;
        # across sectors tickers are unique
        out[tk] = float(-min(w_short, per_name_cap))
    return out
