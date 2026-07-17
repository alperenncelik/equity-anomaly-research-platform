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
    """OP = Revenue - COGS - (SG&A - R&D) = Revenue - COGS - SG&A + R&D
    [Ball et al. 2016: SG&A net of R&D].

    Phase-2 rule: a MISSING quarterly SG&A is set to 0 and a MISSING R&D is set to 0
    (many firms report neither line); Revenue and COGS are NOT zero-filled -- OP is None
    when either is missing (never fabricated). How often SG&A / R&D were zero-filled is
    tracked separately by the coverage diagnostic (cashprof/diagnostics.py)."""
    rev = _num(row.get("total_revenue"))
    cogs = _num(row.get("cost_of_revenue"))
    if rev is None or cogs is None:
        return None
    sga = _num(row.get("sga")) or 0.0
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
    uncomputable. Deflated the SAME way as cbop_scaled so the two are comparable. This is
    the phase-2 Raw OP comparator."""
    op = operating_profitability(row_t)
    denom = average_total_assets(row_t, row_t4)
    if op is None or denom is None:
        return None
    return float(op / denom)


# ── PHASE-2 HEADLINE: core CbOP over the three WELL-COVERED current WC items only ──
# The preflight showed EODHD covers net receivables (93%), inventory (81%), and accounts
# payable (96%) but ALWAYS omits prepaid_expenses / deferred_revenue_current /
# accrued_expenses (their change is fixed at 0), and deferred_revenue_long_term is
# non-current + only ~50% covered (EXCLUDED from the headline; see secondary variant).

_CORE_CURRENT_COMPONENTS: tuple[tuple[str, float], ...] = (
    ("net_receivables", -1.0),
    ("inventory", -1.0),
    ("accounts_payable", +1.0),
)


def required_yoy_change(row_t: dict, row_t4: dict, field: str) -> Optional[float]:
    """YoY change that MUST be observed: X_t - X_{t-4}, or None when EITHER endpoint is
    missing. Used for the three CORE current items -- a row is NOT CbOP-computable unless
    all three are present at t AND t-4 (they are never zero-filled just because a
    company-quarter lacks the field)."""
    a = _num(row_t.get(field))
    b = _num(row_t4.get(field))
    if a is None or b is None:
        return None
    return float(a - b)


def core_cbop_numerator(row_t: dict, row_t4: dict) -> Optional[float]:
    """CoreCbOPNumerator = OP - dNetReceivables - dInventory + dAccountsPayable (all YoY).
    None when OP is uncomputable OR any of the three core current items lacks an endpoint.
    Structurally-absent components (prepaid, current deferred revenue, accrued expenses)
    have their change fixed at 0 and so drop out."""
    op = operating_profitability(row_t)
    if op is None:
        return None
    total = op
    for field, sign in _CORE_CURRENT_COMPONENTS:
        d = required_yoy_change(row_t, row_t4, field)
        if d is None:
            return None
        total += sign * d
    return float(total)


def core_cbop(row_t: dict, row_t4: dict) -> Optional[float]:
    """HEADLINE phase-2 signal: core CbOP numerator deflated by AVERAGE total assets.
    None when the numerator is uncomputable or average assets are missing/non-positive."""
    num = core_cbop_numerator(row_t, row_t4)
    denom = average_total_assets(row_t, row_t4)
    if num is None or denom is None:
        return None
    return float(num / denom)


def secondary_cbop_numerator(row_t: dict, row_t4: dict) -> Optional[float]:
    """SECONDARY variant: core numerator + dDeferredRevenueLongTerm, where the deferred-
    revenue-long-term change is the actual YoY when both quarters are available and
    ZERO-FILLED otherwise (it is only ~50% covered; its zero-fill rate is reported).
    None only when the core numerator is uncomputable -- this variant never replaces or
    contaminates the headline."""
    num = core_cbop_numerator(row_t, row_t4)
    if num is None:
        return None
    # yoy_change zero-fills when an endpoint is missing (exactly the secondary rule).
    return float(num + yoy_change(row_t, row_t4, "deferred_revenue_long_term"))


def secondary_cbop(row_t: dict, row_t4: dict) -> Optional[float]:
    """SECONDARY variant deflated by AVERAGE total assets (reported separately, NOT the
    headline)."""
    num = secondary_cbop_numerator(row_t, row_t4)
    denom = average_total_assets(row_t, row_t4)
    if num is None or denom is None:
        return None
    return float(num / denom)


# ── EXPLORATORY: investment / asset-growth factor (Cooper-Gulen-Schill 2008 / FF5 CMA) ──


def asset_growth(row_t: dict, row_t4: dict) -> Optional[float]:
    """Year-over-year asset growth: (TotalAssets_t - TotalAssets_{t-4}) / TotalAssets_{t-4}.

    This is the RAW investment measure (HIGH = aggressive/expanding, LOW = conservative).
    None when TotalAssets_t is missing or TotalAssets_{t-4} is missing/non-positive (an
    undefinable base) -- never fabricated. The LONG/SHORT DIRECTION is NOT decided here;
    see cashprof.scorers.investment_score, which negates this into the ranking score so
    LOW growth is the long leg (the pre-declared CMA / conservative-minus-aggressive sign)."""
    a = _num(row_t.get("total_assets"))
    b = _num(row_t4.get("total_assets"))
    if a is None or b is None or b <= 0.0:
        return None
    return float((a - b) / b)
