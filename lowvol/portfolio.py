"""lowvol/portfolio.py -- PURE target-weight construction for C1 / H1b.

Within each sector (>= MIN_SECTOR_NAMES eligible names), rank by realized volatility:
BOTTOM 1/n_buckets (LOW vol) -> LONG, TOP 1/n_buckets (HIGH vol) -> SHORT (same count per side
within a sector, so the book is sector-balanced by name count).

HEADLINE construction (fixed): DOLLAR-neutral, each leg gross = GROSS_TARGET / 2, NO beta
scaling. Market neutrality is CLAIMED via the dollar-neutral construction and VERIFIED ex-post
against the |aligned beta| gate -- deliberately not engineered by beta-scaling (the section-8
leak). PER_NAME_CAP is applied AFTER scaling and excess is dropped (never renormalized).

`beta_scaled=True` (REPORTED-ONLY diagnostic) instead scales the legs to ex-ante beta
neutrality by leg-average shrunk beta (the lowbeta/section-8 recipe), to demonstrate the
dollar-neutral headline avoids that leak. Pure: dict in, dict out; NaN vol / unknown sector
excluded, never guessed.
"""

from __future__ import annotations

import math

from lowvol.params import GROSS_TARGET, MIN_SECTOR_NAMES, PER_NAME_CAP


def target_weights(
    vols: dict[str, float],
    sectors: dict[str, str | None],
    n_buckets: int,
    gross_target: float = GROSS_TARGET,
    per_name_cap: float = PER_NAME_CAP,
    min_sector_names: int = MIN_SECTOR_NAMES,
    beta_scaled: bool = False,
    betas: dict[str, float] | None = None,
) -> dict[str, float]:
    """Signed target weights (fraction of capital) keyed by ticker. `vols`: realized vol per
    ticker (NaN/None -> excluded). Returns {} when no sector can form both buckets."""
    if n_buckets < 2:
        raise ValueError("n_buckets must be >= 2")

    by_sector: dict[str, list[tuple[str, float]]] = {}
    for tk, v in vols.items():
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
        names.sort(key=lambda kv: (kv[1], kv[0]))  # vol asc; ticker tie-break
        k = max(1, len(names) // n_buckets)
        longs.extend(tk for tk, _ in names[:k])  # LOWEST vol -> LONG
        shorts.extend(tk for tk, _ in names[-k:])  # HIGHEST vol -> SHORT

    if not longs or not shorts:
        return {}

    if beta_scaled and betas:
        bl = [betas[tk] for tk in longs if betas.get(tk) is not None and math.isfinite(betas[tk])]
        bs = [betas[tk] for tk in shorts if betas.get(tk) is not None and math.isfinite(betas[tk])]
        if not bl or not bs:
            return {}
        b_long, b_short = sum(bl) / len(bl), sum(bs) / len(bs)
        if b_long + b_short <= 0.0:
            return {}
        leg_long = gross_target * b_short / (b_long + b_short)
        leg_short = gross_target * b_long / (b_long + b_short)
    else:
        leg_long = leg_short = gross_target / 2.0  # DOLLAR-neutral headline

    w_long = leg_long / len(longs)
    w_short = leg_short / len(shorts)

    out: dict[str, float] = {}
    for tk in longs:
        out[tk] = float(min(w_long, per_name_cap))
    for tk in shorts:
        out[tk] = float(-min(w_short, per_name_cap))
    return out
