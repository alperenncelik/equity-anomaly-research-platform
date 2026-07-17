"""cashprof/portfolio.py -- PURE dollar- + sector-neutral quintile construction.

Reproduces the FROZEN qualfactor/portfolio.py:target_weights behavior (copied here, NOT
imported, so the frozen package stays byte-identical) plus a cross-sectional z-score used
as the ranking key. Within each sector (>= min_sector_names eligible names), rank by score
and go LONG the TOP 1/n_buckets / SHORT the BOTTOM 1/n_buckets, equal name count per side.
DOLLAR-neutral: each leg gross = gross_target / 2, equal-weight, NO beta scaling.
PER_NAME_CAP is applied AFTER scaling and excess is DROPPED (never renormalized). Pure:
dict in, dict out; NaN score / unknown sector excluded, never guessed.
"""

from __future__ import annotations

import math

from cashprof.params import GROSS_TARGET, MIN_SECTOR_NAMES, N_BUCKETS, PER_NAME_CAP


def winsorize(scores: dict[str, float], lo_pct: float = 0.01, hi_pct: float = 0.99) -> dict[str, float]:
    """Cross-sectional winsorization: clip each score to the [lo_pct, hi_pct] empirical
    quantiles of the rebalance-date cross-section. ORDER-PRESERVING (a monotonic clip), so
    for a rank-based quintile book it does not change quintile membership -- it only bounds
    the tails before z-scoring. NaN/None inputs are dropped. Pure; dict in, dict out."""
    vals = sorted(float(v) for v in scores.values() if v is not None and math.isfinite(float(v)))
    if not vals:
        return {}
    n = len(vals)
    lo = vals[max(0, min(n - 1, int(math.floor(lo_pct * (n - 1)))))]
    hi = vals[max(0, min(n - 1, int(math.ceil(hi_pct * (n - 1)))))]
    out: dict[str, float] = {}
    for tk, v in scores.items():
        if v is None or not math.isfinite(float(v)):
            continue
        out[tk] = float(min(max(float(v), lo), hi))
    return out


def cross_sectional_zscore(scores: dict[str, float]) -> dict[str, float]:
    """Cross-sectional z-score of raw scores within one rebalance-date universe:
    z = (x - mean) / std (population std). No winsorization (qualfactor introduces none, so
    neither do we). A degenerate cross-section (std == 0) maps every name to 0.0. NaN/None
    inputs are dropped. Order-preserving, so quintiles on z == quintiles on the raw score."""
    vals = [(tk, float(v)) for tk, v in scores.items() if v is not None and math.isfinite(float(v))]
    if not vals:
        return {}
    mean = sum(v for _, v in vals) / len(vals)
    var = sum((v - mean) ** 2 for _, v in vals) / len(vals)
    sd = math.sqrt(var)
    if sd == 0.0:
        return {tk: 0.0 for tk, _ in vals}
    return {tk: float((v - mean) / sd) for tk, v in vals}


def target_weights(
    scores: dict[str, float],
    sectors: dict[str, str | None],
    n_buckets: int = N_BUCKETS,
    gross_target: float = GROSS_TARGET,
    per_name_cap: float = PER_NAME_CAP,
    min_sector_names: int = MIN_SECTOR_NAMES,
) -> dict[str, float]:
    """Signed target weights (fraction of capital) keyed by ticker. LONG highest score,
    SHORT lowest, within each sector. Returns {} when no sector can form both buckets.
    Byte-for-byte the qualfactor construction (copied, not imported)."""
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
        names.sort(key=lambda kv: (kv[1], kv[0]))  # score ascending; ticker tie-break
        k = max(1, len(names) // n_buckets)
        longs.extend(tk for tk, _ in names[-k:])  # HIGHEST score -> LONG
        shorts.extend(tk for tk, _ in names[:k])  # LOWEST score -> SHORT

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
