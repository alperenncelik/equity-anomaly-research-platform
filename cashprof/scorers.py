"""cashprof/scorers.py -- PIT (t, t-4) row selection + per-strategy score functions.

A score function has the signature score_fn(fund_panel, ticker, as_of_iso) -> float | None
and is the ONLY strategy-specific input to the engine, so core CbOP, the secondary variant,
Raw OP, and GP all run through the identical fold/portfolio/return machinery. Fundamental
availability is PIT-lagged through fundpanel (knowable_date = real filing_date where
available, else the labelled proxy); the year-over-year (t-4) row is matched by period_end
among PIT-visible rows only (no look-ahead). GP reuses the FROZEN pure function via a
read-only import (qualfactor is NOT modified). No network.
"""

from __future__ import annotations

from typing import Optional

from cashprof.coverage import prior_year_row
from cashprof.params import YOY_LAG_DAYS, YOY_MATCH_TOLERANCE_DAYS
from cashprof.signal import core_cbop, op_scaled, secondary_cbop
from qualfactor.signal import gross_profitability  # read-only import; qualfactor untouched


def pit_visible_rows(fund_panel, ticker: str, as_of_iso: str) -> list[dict]:
    """PIT-visible fundamentals rows for a ticker (knowable_date <= as_of), ascending by
    period_end_date. Uses fund_panel.rows_for (the enriched, filing-lagged rows) filtered by
    knowable_date -- so nothing filed after the rebalance date is ever seen."""
    rows = [
        r
        for r in fund_panel.rows_for(ticker)
        if r.get("knowable_date") and r["knowable_date"] <= as_of_iso
    ]
    rows.sort(key=lambda r: r.get("period_end_date") or "")
    return rows


def t_and_prior(fund_panel, ticker: str, as_of_iso: str) -> tuple[Optional[dict], Optional[dict]]:
    """(row_t, row_t4) as of `as_of_iso`: the latest PIT-visible quarter and its ~1-year-
    prior match (period_end within tolerance of t-lag). Either may be None."""
    rows = pit_visible_rows(fund_panel, ticker, as_of_iso)
    if not rows:
        return None, None
    row_t = rows[-1]
    row_t4 = prior_year_row(rows, len(rows) - 1, YOY_LAG_DAYS, YOY_MATCH_TOLERANCE_DAYS)
    return row_t, row_t4


def core_cbop_score(fund_panel, ticker: str, as_of_iso: str) -> Optional[float]:
    """HEADLINE: deflated core CbOP; None unless OP, the three core current items (at t and
    t-4) and average total assets are all available."""
    row_t, row_t4 = t_and_prior(fund_panel, ticker, as_of_iso)
    if row_t is None or row_t4 is None:
        return None
    return core_cbop(row_t, row_t4)


def secondary_cbop_score(fund_panel, ticker: str, as_of_iso: str) -> Optional[float]:
    """SECONDARY variant: core CbOP + zero-filled deferred-revenue-long-term change."""
    row_t, row_t4 = t_and_prior(fund_panel, ticker, as_of_iso)
    if row_t is None or row_t4 is None:
        return None
    return secondary_cbop(row_t, row_t4)


def raw_op_score(fund_panel, ticker: str, as_of_iso: str) -> Optional[float]:
    """Raw OP comparator: OP / average total assets (no working-capital adjustment)."""
    row_t, row_t4 = t_and_prior(fund_panel, ticker, as_of_iso)
    if row_t is None or row_t4 is None:
        return None
    return op_scaled(row_t, row_t4)


def gp_score(fund_panel, ticker: str, as_of_iso: str) -> Optional[float]:
    """GP comparator: the FROZEN gross_profitability of the latest PIT-visible quarter
    (single-quarter, deflated by current total assets; no t-4 needed)."""
    row_t, _ = t_and_prior(fund_panel, ticker, as_of_iso)
    if row_t is None:
        return None
    return gross_profitability(row_t)


# Registry consumed by the runner -- ordered so the headline is first.
SCORERS: dict[str, object] = {
    "core_cbop": core_cbop_score,
    "secondary_cbop": secondary_cbop_score,
    "raw_op": raw_op_score,
    "gp": gp_score,
}
