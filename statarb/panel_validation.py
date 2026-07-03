"""statarb/panel_validation.py -- permanent, tested price-panel validation.

A column (name) that FAILS any check is EXCLUDED for that build window and REPORTED in the
panel summary -- NEVER silently repaired (no NaN-patching of individual prints). All checks are
DATA-INTEGRITY guards (physical bounds on a real equity price series), not strategy knobs:

  * POSITIVE -- every finite price > 0. A non-positive adjusted_close is an underflow (e.g. a
    total-return adjusted_close rounding to 0.0000, which yields a +inf daily return).
  * OFF-MEDIAN -- no finite price < LOW_FRAC or > HIGH_MULT of the name's OWN median. A print
    wildly off the median is a corrupt underflow/spike (e.g. KBL: total-return alternates
    ~0.001 vs a ~217 median; sizing at 0.001 would buy ~1e9 shares).
  * JUMP (SPLIT-AWARE) -- no day-over-day price ratio above MAX_SPLIT_RATIO or below its
    reciprocal. The bound is set WIDE enough to tolerate a legitimate split / reverse-split
    (which a well-adjusted series should not even show), so only glitch-scale corruption trips.

No-op for clean split-only raw closes (always > 0, no underflow/spike, no unexplained jump), so
prior split-only results are byte-unchanged. Native numpy in; no IO, no settings.
"""

from __future__ import annotations

import numpy as np

LOW_FRAC = 0.01  # a finite price < 1% of the name's median -> underflow
HIGH_MULT = 100.0  # a finite price > 100x the name's median -> spike
MAX_SPLIT_RATIO = 15.0  # split-aware: tolerate up to a 15:1 corporate action; beyond -> corrupt


def validate_columns(prices: np.ndarray, tickers: list[str]) -> tuple[list[int], list[dict]]:
    """Validate each column of a (T, N) price panel.

    Returns (keep_idx, violations): `keep_idx` = column indices to KEEP (in order);
    `violations` = [{ticker, reason, detail}] for EXCLUDED names. An all-NaN column is KEPT
    here (build_panel's own no-history handling owns that case)."""
    prices = np.asarray(prices, dtype=float)
    keep: list[int] = []
    violations: list[dict] = []
    for j, tk in enumerate(tickers):
        col = prices[:, j]
        fin = col[np.isfinite(col)]
        if fin.size == 0:
            keep.append(j)
            continue
        reason = None
        detail = None
        if np.any(fin <= 0.0):
            reason = "non-positive price"
            detail = {"min_price": float(np.min(fin))}
        else:
            med = float(np.median(fin))
            if med > 0.0 and float(np.min(fin)) < LOW_FRAC * med:
                reason = f"price < {LOW_FRAC:.0%} of median (underflow)"
                detail = {"min_price": float(np.min(fin)), "median": med}
            elif med > 0.0 and float(np.max(fin)) > HIGH_MULT * med:
                reason = f"price > {HIGH_MULT:g}x median (spike)"
                detail = {"max_price": float(np.max(fin)), "median": med}
            else:
                with np.errstate(invalid="ignore", divide="ignore"):
                    ratios = col[1:] / col[:-1]
                r = ratios[np.isfinite(ratios) & (ratios > 0.0)]
                if r.size and (np.any(r > MAX_SPLIT_RATIO) or np.any(r < 1.0 / MAX_SPLIT_RATIO)):
                    reason = f"day-over-day jump beyond {MAX_SPLIT_RATIO:g}x (beyond split scale)"
                    detail = {"max_ratio": float(np.max(r)), "min_ratio": float(np.min(r))}
        if reason is not None:
            violations.append({"ticker": tk, "reason": reason, "detail": detail})
        else:
            keep.append(j)
    return keep, violations
