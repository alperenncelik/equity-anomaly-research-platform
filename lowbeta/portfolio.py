"""lowbeta/portfolio.py — PURE target-weight construction for the BAB book.

Within each sector (>= MIN_SECTOR_NAMES eligible names), rank by shrunk beta:
bottom 1/n_buckets → LONG candidates, top 1/n_buckets → SHORT candidates (the
same count per side within a sector, so the book is sector-balanced by name
count before leg scaling). Legs are equal-weighted, then scaled to EX-ANTE
BETA NEUTRALITY with total gross = GROSS_TARGET:

    L = G * bH / (bL + bH),  S = G * bL / (bL + bH)
    ⇒ L * bL = S * bH  (long-leg beta dollars = short-leg beta dollars)

where bL/bH are the equal-weight average shrunk betas of the long/short legs.
The book is deliberately NOT dollar-neutral — beta neutrality is the target;
|beta| is verified ex-post against the pre-registered gate. PER_NAME_CAP is
applied AFTER scaling and excess is dropped (never renormalized): conservative
under-gross rather than silent concentration.

Pure function: dict/np in, dict out. No IO, no look-ahead, no fabrication —
names with NaN beta or unknown sector are simply excluded.
"""

from __future__ import annotations

import math

from lowbeta.params import GROSS_TARGET, MIN_SECTOR_NAMES, PER_NAME_CAP


def target_weights(
    betas: dict[str, float],
    sectors: dict[str, str | None],
    n_buckets: int,
    gross_target: float = GROSS_TARGET,
    per_name_cap: float = PER_NAME_CAP,
    min_sector_names: int = MIN_SECTOR_NAMES,
) -> dict[str, float]:
    """Signed target weights (fraction of capital) keyed by ticker.

    betas: shrunk beta per ticker (NaN/None → excluded).
    sectors: sector label per ticker (None/'Unknown' → excluded).
    Returns {} when no sector can form both buckets.
    """
    if n_buckets < 2:
        raise ValueError("n_buckets must be >= 2")

    by_sector: dict[str, list[tuple[str, float]]] = {}
    for tk, b in betas.items():
        if b is None or not math.isfinite(float(b)):
            continue
        sec = sectors.get(tk)
        if not sec or sec == "Unknown":
            continue
        by_sector.setdefault(str(sec), []).append((tk, float(b)))

    longs: list[tuple[str, float]] = []
    shorts: list[tuple[str, float]] = []
    for sec, names in by_sector.items():
        if len(names) < max(min_sector_names, n_buckets):
            continue
        names.sort(key=lambda kv: (kv[1], kv[0]))  # beta asc; ticker tie-break
        k = max(1, len(names) // n_buckets)
        longs.extend(names[:k])  # lowest beta
        shorts.extend(names[-k:])  # highest beta

    if not longs or not shorts:
        return {}

    b_long = sum(b for _, b in longs) / len(longs)
    b_short = sum(b for _, b in shorts) / len(shorts)
    if b_long + b_short <= 0.0:  # degenerate (both legs ~0/negative beta)
        return {}

    leg_long = gross_target * b_short / (b_long + b_short)
    leg_short = gross_target * b_long / (b_long + b_short)

    w_long = leg_long / len(longs)
    w_short = leg_short / len(shorts)

    out: dict[str, float] = {}
    for tk, _ in longs:
        out[tk] = float(min(w_long, per_name_cap))
    for tk, _ in shorts:
        # a name can appear once only (long and short buckets are disjoint by
        # construction within a sector; across sectors tickers are unique)
        out[tk] = float(-min(w_short, per_name_cap))
    return out
