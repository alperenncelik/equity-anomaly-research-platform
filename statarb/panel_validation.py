"""statarb/panel_validation.py -- permanent, tested price-panel validation (FROZEN for C2).

A column (name) that FAILS a check is EXCLUDED for that build window and REPORTED -- NEVER
silently repaired. All checks are DATA-INTEGRITY guards, not strategy knobs:

  * POSITIVE -- every finite price > 0 (a non-positive adjusted_close is an underflow).
  * JUMP (SPLIT-AWARE) -- no day-over-day ratio above MAX_SPLIT_RATIO or below its reciprocal
    (tolerates a legitimate split; catches glitch-scale swings, e.g. KBL 0.001<->287).
  * OFF-MEDIAN, with a RAW CROSS-CONSISTENCY rule -- a print < LOW_FRAC or > HIGH_MULT of the
    name's OWN (adjusted) median is a CANDIDATE, but it is EXCLUDED only if the RAW close series
    is INCONSISTENT on the same dates (the corruption signature); a raw-CONSISTENT extreme is
    KEPT and reported as `extreme_but_consistent`. "Raw inconsistent" = no raw provided, OR the
    raw close on the flagged dates is non-positive / off its OWN raw median, OR the global
    adjustment factor (adj median / raw median) is absurd (> FACTOR_MAX) -- the last is the
    total-return corruption signature (e.g. ACOR adj-median $2778 vs raw-median $23 = 120x,
    impossible; vs AMC 8.7x, a real 1:10 reverse split, which survives).

No-op for clean split-only raw closes (always > 0, no underflow/spike/jump, factor 1), so prior
split-only results are byte-unchanged. Native numpy in; no IO, no settings.
"""

from __future__ import annotations

import numpy as np

LOW_FRAC = 0.01  # a finite price < 1% of the name's median -> off-median (underflow) candidate
HIGH_MULT = 100.0  # a finite price > 100x the name's median -> off-median (spike) candidate
MAX_SPLIT_RATIO = (
    15.0  # split-aware jump: tolerate up to a 15:1 corporate action; beyond -> corrupt
)
FACTOR_MAX = 25.0  # |adj median / raw median| above this = corrupt total-return adjustment


def _off_median(fin: np.ndarray, med: float) -> bool:
    return float(np.min(fin)) < LOW_FRAC * med or float(np.max(fin)) > HIGH_MULT * med


def _raw_consistent(adj_col: np.ndarray, adj_med: float, raw_col: np.ndarray | None) -> bool:
    """True iff an off-median (adjusted) extreme is CORROBORATED by the raw close -> KEEP as
    extreme_but_consistent. False (exclude) if no raw, or the raw close on the flagged dates is
    non-positive / off its own raw median, or the global adj/raw factor is absurd."""
    if raw_col is None:
        return False
    raw_col = np.asarray(raw_col, dtype=float)
    rf = raw_col[np.isfinite(raw_col)]
    if rf.size == 0 or np.any(rf <= 0.0):
        return False
    raw_med = float(np.median(rf))
    if raw_med <= 0.0:
        return False
    factor = adj_med / raw_med  # absurd global mis-scaling = corrupt total-return adjustment
    if factor > FACTOR_MAX or factor < 1.0 / FACTOR_MAX:
        return False
    flagged = np.isfinite(adj_col) & (
        (adj_col < LOW_FRAC * adj_med) | (adj_col > HIGH_MULT * adj_med)
    )
    rr = raw_col[flagged]
    rr = rr[np.isfinite(rr)]
    if rr.size == 0:
        return False
    # the raw close on the flagged dates must itself be a plausible real value
    if np.any(rr <= 0.0) or np.any(rr < LOW_FRAC * raw_med) or np.any(rr > HIGH_MULT * raw_med):
        return False
    return True


def validate_columns(
    prices: np.ndarray, tickers: list[str], raw_prices: np.ndarray | None = None
) -> tuple[list[int], list[dict], list[dict]]:
    """Validate each column of a (T, N) adjusted-price panel.

    `raw_prices` (optional, (T, N) aligned to `prices`) supplies the RAW close series used by the
    off-median cross-consistency rule; a column with no raw is a NaN column there.

    Returns (keep_idx, excluded, extreme_but_consistent):
      * keep_idx -- column indices to KEEP (in order; includes extreme_but_consistent);
      * excluded -- [{ticker, reason, detail}] for EXCLUDED names;
      * extreme_but_consistent -- [{ticker, reason, detail}] for off-median names KEPT because the
        raw close corroborates the extreme.
    An all-NaN column is KEPT here (build_panel owns the no-history drop)."""
    prices = np.asarray(prices, dtype=float)
    raw = np.asarray(raw_prices, dtype=float) if raw_prices is not None else None
    keep: list[int] = []
    excluded: list[dict] = []
    extreme: list[dict] = []
    for j, tk in enumerate(tickers):
        col = prices[:, j]
        fin = col[np.isfinite(col)]
        if fin.size == 0:
            keep.append(j)
            continue
        if np.any(fin <= 0.0):
            excluded.append(
                {
                    "ticker": tk,
                    "reason": "non-positive price",
                    "detail": {"min_price": float(np.min(fin))},
                }
            )
            continue
        with np.errstate(invalid="ignore", divide="ignore"):
            ratios = col[1:] / col[:-1]
        r = ratios[np.isfinite(ratios) & (ratios > 0.0)]
        if r.size and (
            float(np.max(r)) > MAX_SPLIT_RATIO or float(np.min(r)) < 1.0 / MAX_SPLIT_RATIO
        ):
            excluded.append(
                {
                    "ticker": tk,
                    "reason": f"day-over-day jump beyond {MAX_SPLIT_RATIO:g}x (beyond split scale)",
                    "detail": {"max_ratio": float(np.max(r)), "min_ratio": float(np.min(r))},
                }
            )
            continue
        med = float(np.median(fin))
        if med > 0.0 and _off_median(fin, med):
            raw_col = raw[:, j] if raw is not None else None
            detail = {
                "min_price": float(np.min(fin)),
                "max_price": float(np.max(fin)),
                "median": med,
            }
            if _raw_consistent(col, med, raw_col):
                extreme.append(
                    {
                        "ticker": tk,
                        "reason": "extreme_but_consistent (raw close corroborates)",
                        "detail": detail,
                    }
                )
                keep.append(j)
            else:
                tag = "(raw-inconsistent)" if raw_col is not None else "(no raw -- candidate)"
                excluded.append({"ticker": tk, "reason": f"off-median {tag}", "detail": detail})
            continue
        keep.append(j)
    return keep, excluded, extreme
