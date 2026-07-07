"""qualfactor/portfolio.py -- PURE target-weight construction for the GP quality book.

Within each sector (>= MIN_SECTOR_NAMES eligible names), rank by gross profitability and go
LONG the TOP 1/n_buckets (HIGH GP) / SHORT the BOTTOM 1/n_buckets (LOW GP), same name count per
side within a sector so the book is sector-balanced by name count. DOLLAR-neutral: each leg gross
= GROSS_TARGET / 2, equal-weight, NO beta scaling (market neutrality is CLAIMED via the
dollar-neutral construction and VERIFIED ex-post against the |aligned beta| gate). PER_NAME_CAP
is applied AFTER scaling and excess is dropped (never renormalized). Pure: dict in, dict out;
NaN score / unknown sector excluded, never guessed.
"""

from __future__ import annotations

import math

from qualfactor.params import GROSS_TARGET, MIN_SECTOR_NAMES, PER_NAME_CAP


def target_weights(
    scores: dict[str, float],
    sectors: dict[str, str | None],
    n_buckets: int,
    gross_target: float = GROSS_TARGET,
    per_name_cap: float = PER_NAME_CAP,
    min_sector_names: int = MIN_SECTOR_NAMES,
) -> dict[str, float]:
    """Signed target weights (fraction of capital) keyed by ticker. `scores`: GP per ticker
    (NaN/None -> excluded). LONG highest GP, SHORT lowest. Returns {} when no sector can form
    both buckets."""
    if n_buckets < 2:
        raise ValueError("n_buckets must be >= 2")

    by_sector: dict[str, list[tuple[str, float]]] = {}
    for tk, v in scores.items():
        if v is None or not math.isfinite(float(v)):
            continue
        sec = sectors.get(tk)
        if not sec or sec == "Unknown":
            continue
        by_sector.setdefault(str(sec), []).append((tk, float(v)))

    longs: list[str] = []
    shorts: list[str] = []
    for _sec, names in by_sector.items():
        if len(names) < max(min_sector_names, n_buckets):
            continue
        names.sort(key=lambda kv: (kv[1], kv[0]))  # GP ascending; ticker tie-break
        k = max(1, len(names) // n_buckets)
        longs.extend(tk for tk, _ in names[-k:])  # HIGHEST GP -> LONG
        shorts.extend(tk for tk, _ in names[:k])  # LOWEST GP -> SHORT

    if not longs or not shorts:
        return {}

    leg = gross_target / 2.0  # DOLLAR-neutral
    w_long = leg / len(longs)
    w_short = leg / len(shorts)

    out: dict[str, float] = {}
    for tk in longs:
        out[tk] = float(min(w_long, per_name_cap))
    for tk in shorts:
        out[tk] = float(-min(w_short, per_name_cap))
    return out
