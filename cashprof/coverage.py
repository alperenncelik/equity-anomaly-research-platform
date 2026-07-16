"""cashprof/coverage.py -- PURE per-field coverage counting for the CbOP preflight.

The binding data risk for CbOP-on-EODHD is whether the working-capital accrual line
items are actually available. These functions count, over a survivorship-free set of
name-quarters, (a) the fraction with each CbOP input present, and (b) the fraction with
ENOUGH to compute CbOP at all. No IO, no network; everything is native-typed and
JSON-safe. An absent line item is COUNTED missing, never fabricated.
"""

from __future__ import annotations

from datetime import date, timedelta

from cashprof.params import YOY_LAG_DAYS, YOY_MATCH_TOLERANCE_DAYS
from cashprof.signal import cbop_scaled

# Operating-profitability inputs and working-capital accrual stocks CbOP reads. The
# first three (revenue/COGS/assets) are the pre-existing high-coverage fields; the rest
# are the ADDITIVE inputs whose coverage is the binding question.
INCOME_INPUTS: tuple[str, ...] = ("total_revenue", "cost_of_revenue", "sga", "research_development")
BALANCE_INPUTS: tuple[str, ...] = (
    "total_assets",
    "net_receivables",
    "inventory",
    "prepaid_expenses",
    "accounts_payable",
    "deferred_revenue_current",
    "deferred_revenue_long_term",
    "accrued_expenses",
)
CBOP_INPUT_FIELDS: tuple[str, ...] = INCOME_INPUTS + BALANCE_INPUTS


def _is_present(row: dict, field: str) -> bool:
    v = row.get(field)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def prior_year_row(
    rows: list, i: int, lag_days: int = YOY_LAG_DAYS, tol_days: int = YOY_MATCH_TOLERANCE_DAYS
):
    """The row ~1 year before rows[i] -- the one whose period_end_date is closest to
    rows[i]'s minus lag_days, within tol_days -- or None. `rows` must be ascending by
    period_end_date; only EARLIER rows (index < i) are considered (no look-ahead)."""
    try:
        anchor = date.fromisoformat(rows[i]["period_end_date"])
    except (ValueError, TypeError, KeyError):
        return None
    target = anchor - timedelta(days=lag_days)
    best, best_gap = None, None
    for j in range(i):
        try:
            d = date.fromisoformat(rows[j]["period_end_date"])
        except (ValueError, TypeError, KeyError):
            continue
        gap = abs((d - target).days)
        if gap <= tol_days and (best_gap is None or gap < best_gap):
            best, best_gap = rows[j], gap
    return best


def field_presence(rows_by_ticker: dict) -> dict:
    """Per-field {present, total, fraction} over ALL name-quarters."""
    present = {f: 0 for f in CBOP_INPUT_FIELDS}
    total = 0
    for rows in rows_by_ticker.values():
        for row in rows:
            total += 1
            for f in CBOP_INPUT_FIELDS:
                if _is_present(row, f):
                    present[f] += 1
    return {
        f: {
            "present": present[f],
            "total": total,
            "fraction": float(present[f] / total) if total else 0.0,
        }
        for f in CBOP_INPUT_FIELDS
    }


def computable_fraction(rows_by_ticker: dict) -> dict:
    """Fraction of name-quarters with ENOUGH to compute CbOP at all: OP computable at t,
    a matched prior-year (t-4) row, and average total assets computable. Absent accrual
    components do NOT block computability (their change zero-fills) -- they only weaken
    the signal, so OP + deflator availability is the binding gate."""
    computable, paired, total = 0, 0, 0
    for rows in rows_by_ticker.values():
        srows = sorted(rows, key=lambda r: r.get("period_end_date") or "")
        for i in range(len(srows)):
            total += 1
            prev = prior_year_row(srows, i)
            if prev is None:
                continue
            paired += 1
            if cbop_scaled(srows[i], prev) is not None:
                computable += 1
    return {
        "name_quarters": total,
        "with_prior_year_row": paired,
        "cbop_computable": computable,
        "fraction_computable": float(computable / total) if total else 0.0,
    }


def coverage_report(rows_by_ticker: dict) -> dict:
    """Full JSON-safe coverage report: per-field availability + CbOP-computable fraction."""
    return {
        "n_tickers": len(rows_by_ticker),
        "field_coverage": field_presence(rows_by_ticker),
        "computable": computable_fraction(rows_by_ticker),
    }
