"""cashprof/signal.py -- PURE Cash-Based Operating Profitability (CbOP) arithmetic.

Ball, Gerakos, Linnainmaa & Nikolaev (2016). Operating profitability with SG&A net of
R&D, then stripped of working-capital accruals via year-over-year (4-quarter) changes,
deflated by AVERAGE total assets. No IO, no network; every function returns a native
Python float or None (missing input -> None, absent accrual component -> its change
zero-filled, never NaN/inf, never fabricated).

    OP   = Revenue - COGS - (SG&A - R&D)
    CbOP = OP - dReceivables - dInventory - dPrepaid
                + dDeferredRevenue + dPayables + dAccruedExpenses
    score = CbOP / avg(TotalAssets_t, TotalAssets_{t-4})

A row is a fundamentals dict as returned by
EODHDClient.get_fundamentals_history / FundamentalsPanel.as_of (keys: total_revenue,
cost_of_revenue, sga, research_development, net_receivables, inventory,
prepaid_expenses, deferred_revenue_current, deferred_revenue_long_term,
accounts_payable, accrued_expenses, total_assets).
"""

from __future__ import annotations

from typing import Optional

# Working-capital accrual components and their SIGN in the CbOP adjustment
# (CbOP = OP + sum(sign * dComponent)). An INCREASE in an asset accrual (receivables,
# inventory, prepaid) is non-cash profit -> subtract; an INCREASE in a liability accrual
# (deferred revenue, payables, accrued expenses) is cash retained -> add. Deferred
# revenue is summed over current + long-term.
_ACCRUAL_COMPONENTS: tuple[tuple[str, float], ...] = (
    ("net_receivables", -1.0),
    ("inventory", -1.0),
    ("prepaid_expenses", -1.0),
    ("deferred_revenue_current", +1.0),
    ("deferred_revenue_long_term", +1.0),
    ("accounts_payable", +1.0),
    ("accrued_expenses", +1.0),
)


def _num(x) -> Optional[float]:
    """Native float if x is a real finite number, else None (bools are NOT numbers)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def operating_profitability(row: dict) -> Optional[float]:
    """OP = Revenue - COGS - (SG&A - R&D) [Ball et al.: SG&A net of R&D].

    Requires revenue, COGS and SG&A present; a missing R&D is treated as 0 (a firm with
    no reported R&D line). None when a required input is missing -- never fabricated."""
    rev = _num(row.get("total_revenue"))
    cogs = _num(row.get("cost_of_revenue"))
    sga = _num(row.get("sga"))
    if rev is None or cogs is None or sga is None:
        return None
    rnd = _num(row.get("research_development")) or 0.0
    return float(rev - cogs - (sga - rnd))


def yoy_change(row_t: dict, row_t4: dict, field: str) -> float:
    """Year-over-year (4-quarter) change of a balance-sheet stock. Per Ball-Gerakos-
    Linnainmaa-Nikolaev (2016) the change is ZERO-FILLED when EITHER endpoint is missing
    (an absent component contributes 0 to the accrual adjustment, and is counted as
    missing by the coverage diagnostic -- not fabricated as a real value)."""
    a = _num(row_t.get(field))
    b = _num(row_t4.get(field))
    if a is None or b is None:
        return 0.0
    return float(a - b)


def cash_based_op(row_t: dict, row_t4: dict) -> Optional[float]:
    """CbOP = OP - dReceivables - dInventory - dPrepaid + dDeferredRevenue + dPayables
    + dAccruedExpenses (all YoY, t vs t-4; absent components zero-filled). None when OP
    is uncomputable at t."""
    op = operating_profitability(row_t)
    if op is None:
        return None
    adjustment = 0.0
    for field, sign in _ACCRUAL_COMPONENTS:
        adjustment += sign * yoy_change(row_t, row_t4, field)
    return float(op + adjustment)


def average_total_assets(row_t: dict, row_t4: dict) -> Optional[float]:
    """avg(TotalAssets_t, TotalAssets_{t-4}); None if either is missing or the sum is
    non-positive (an undeflatable denominator)."""
    a = _num(row_t.get("total_assets"))
    b = _num(row_t4.get("total_assets"))
    if a is None or b is None or (a + b) <= 0.0:
        return None
    return float(0.5 * (a + b))


def cbop_scaled(row_t: dict, row_t4: dict) -> Optional[float]:
    """CbOP deflated by AVERAGE total assets (t, t-4). None when uncomputable."""
    cb = cash_based_op(row_t, row_t4)
    denom = average_total_assets(row_t, row_t4)
    if cb is None or denom is None:
        return None
    return float(cb / denom)


def op_scaled(row_t: dict, row_t4: dict) -> Optional[float]:
    """Raw earnings-based OP (NO accrual adjustment) deflated by AVERAGE total assets --
    control (b): whether CbOP adds anything over plain operating profitability. None when
    uncomputable. Deflated the SAME way as cbop_scaled so the two are comparable."""
    op = operating_profitability(row_t)
    denom = average_total_assets(row_t, row_t4)
    if op is None or denom is None:
        return None
    return float(op / denom)
