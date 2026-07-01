"""
statarb/portfolio.py — PHASE 0 sizing: entry/exit state machine + dollar-neutral,
gross-capped, equal-weight book. Deliberately simple — NO optimizer (that is a
later phase); the point of Phase 0 is to measure whether the raw residual-reversal
signal has net edge, not to squeeze it.

Signals (Avellaneda-Lee thresholds, with hysteresis so positions don't churn on
noise between s_open and s_close):
  * flat  → SHORT if s > +s_open ; LONG if s < -s_open ; else stay flat
  * long  → close (flat) if |s| < s_close ; flip SHORT if s > +s_open ; else hold
  * short → close (flat) if |s| < s_close ; flip LONG if s < -s_open ; else hold
  * a stock with no s-score (model didn't fit) is closed — no signal, no position.

Sizing: every active name gets an EQUAL target weight; longs and shorts are scaled
so Σ longs = Σ|shorts| (dollar-neutral) and Σ|w| = gross_leverage (× capital). If a
day has names on only ONE side, a dollar-neutral book is impossible, so the book is
flat that day (reported) rather than taking one-sided directional risk.

Weights are fractions of capital; native floats.
"""

from __future__ import annotations

from typing import Optional


def desired_sides(
    prev_sides: dict[str, str],
    sscores: dict[str, Optional[float]],
    s_open: float,
    s_close: float,
) -> dict[str, str]:
    """Next-state side ('long'/'short') per ticker given the previous held side and
    the current s-scores. Flat tickers are simply absent from the returned dict."""
    out: dict[str, str] = {}
    for tk, s in sscores.items():
        if s is None:
            continue  # no signal → flat (also closes any prior position)
        prev = prev_sides.get(tk)
        if prev == "long":
            if abs(s) < s_close:
                side = None
            elif s > s_open:
                side = "short"
            else:
                side = "long"
        elif prev == "short":
            if abs(s) < s_close:
                side = None
            elif s < -s_open:
                side = "long"
            else:
                side = "short"
        else:  # flat
            if s > s_open:
                side = "short"
            elif s < -s_open:
                side = "long"
            else:
                side = None
        if side is not None:
            out[tk] = side
    return out


def target_weights(sides: dict[str, str], gross_leverage: float) -> dict[str, float]:
    """Equal-weight, dollar-neutral target weights (fractions of capital) for the
    given sides, capped at `gross_leverage` gross. Returns {} (flat) when either
    side is empty — a one-sided book can't be dollar-neutral."""
    longs = [tk for tk, s in sides.items() if s == "long"]
    shorts = [tk for tk, s in sides.items() if s == "short"]
    if not longs or not shorts:
        return {}

    w_long = 0.5 * gross_leverage / len(longs)
    w_short = -0.5 * gross_leverage / len(shorts)
    weights: dict[str, float] = {}
    for tk in longs:
        weights[tk] = float(w_long)
    for tk in shorts:
        weights[tk] = float(w_short)
    return weights


def sides_from_weights(weights: dict[str, float]) -> dict[str, str]:
    """The realized held side per ticker (drives next day's hysteresis state)."""
    return {tk: ("long" if w > 0 else "short") for tk, w in weights.items() if w != 0.0}
