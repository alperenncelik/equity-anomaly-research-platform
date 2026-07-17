"""cashprof/dataquality.py -- PURE EODHD fundamentals data-quality forensics.

EXPLORATORY, off-ledger DIAGNOSTIC (not a factor test, no GO/NO-GO). Tests whether EODHD's
fundamentals data quality DEGRADES post-2020, which would support the hypothesis that the
observed profitability/OP/GP decay (strong 2015-2020, dead 2021-2026) is partly an EODHD
data-quality artifact rather than real alpha loss. Operates on raw get_fundamentals_history
rows -- no network, no IO; native-typed / JSON-safe.

Rows are bucketed by calendar year (period_end_date) and by sub-period A (period_end <=
2020-12-31) vs B (>= 2021-01-01). The four working-capital fields EODHD structurally lacks
are reported SEPARATELY and never counted as quality loss.
"""

from __future__ import annotations

# Fields that drive the degradation call (their nulls ARE a quality signal).
FACTOR_FIELDS: tuple[str, ...] = (
    "total_revenue",
    "cost_of_revenue",
    "gross_profit",
    "total_assets",
    "shares_outstanding",
    "sga",
    "research_development",
    "net_receivables",
    "inventory",
    "accounts_payable",
)
# Reported separately, NEVER counted as degradation (always null / partial in EODHD).
EXCLUDED_FIELDS: tuple[str, ...] = (
    "prepaid_expenses",
    "deferred_revenue_current",
    "deferred_revenue_long_term",
    "accrued_expenses",
)
EXCLUDED_FIELDS_NOTE = (
    "structurally absent or sparse in EODHD (prepaid_expenses / deferred_revenue_current / "
    "accrued_expenses always null; deferred_revenue_long_term partial) -- reported separately, "
    "NOT counted as quality loss / degradation."
)

A_PERIOD_END_MAX = "2020-12-31"
B_PERIOD_END_MIN = "2021-01-01"
RECENT_YEARS = (2025, 2026)
BASELINE_YEARS = (2015, 2016, 2017, 2018, 2019)
MATERIAL_DROP = 0.10  # >= 10 percentage-point B-below-A drop = "material" (descriptive)


def _present(row: dict, field: str) -> bool:
    v = row.get(field)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _frac(a: int, b: int) -> float:
    return float(a / b) if b else 0.0


def _year(pe) -> int | None:
    try:
        return int(str(pe)[:4])
    except (TypeError, ValueError):
        return None


def _subperiod(pe) -> str | None:
    s = str(pe)[:10]
    if s <= A_PERIOD_END_MAX:
        return "A"
    if s >= B_PERIOD_END_MIN:
        return "B"
    return None


def _bucket_metrics(rows: list, names: set, universe_size: int) -> dict:
    """All metrics for one bucket (a year or a sub-period) of raw rows."""
    n = len(rows)
    present = {f: 0 for f in FACTOR_FIELDS}
    excl = {f: 0 for f in EXCLUDED_FIELDS}
    real_filing = 0
    op_complete = 0
    ta_nonpos = ta_seen = 0
    rev_neg = rev_seen = 0
    gp_gt_rev = gp_rev_seen = 0
    for r in rows:
        for f in FACTOR_FIELDS:
            present[f] += int(_present(r, f))
        for f in EXCLUDED_FIELDS:
            excl[f] += int(_present(r, f))
        if r.get("filing_date_missing") is False:
            real_filing += 1
        if _present(r, "total_revenue") and _present(r, "cost_of_revenue") and _present(r, "total_assets"):
            op_complete += 1
        if _present(r, "total_assets"):
            ta_seen += 1
            ta_nonpos += int(float(r["total_assets"]) <= 0.0)
        if _present(r, "total_revenue"):
            rev_seen += 1
            rev_neg += int(float(r["total_revenue"]) < 0.0)
        if _present(r, "gross_profit") and _present(r, "total_revenue") and float(r["total_revenue"]) > 0.0:
            gp_rev_seen += 1
            gp_gt_rev += int(float(r["gross_profit"]) > float(r["total_revenue"]))
    field_cov = {f: _frac(present[f], n) for f in FACTOR_FIELDS}
    mean_cov = float(sum(field_cov.values()) / len(FACTOR_FIELDS)) if FACTOR_FIELDS else 0.0
    return {
        "n_rows": n,
        "n_names": len(names),
        "names_frac_of_universe": _frac(len(names), universe_size),
        "field_coverage": field_cov,
        "mean_field_coverage": mean_cov,
        "real_filing_rate": _frac(real_filing, n),
        "op_input_complete_frac": _frac(op_complete, n),
        "value_sanity": {
            "total_assets_nonpositive_frac": _frac(ta_nonpos, ta_seen),
            "total_revenue_negative_frac": _frac(rev_neg, rev_seen),
            "gross_profit_gt_revenue_frac": _frac(gp_gt_rev, gp_rev_seen),
        },
        "excluded_field_coverage": {f: _frac(excl[f], n) for f in EXCLUDED_FIELDS},
    }


def analyze_quality(rows_by_ticker: dict, universe_names, years=range(2015, 2027)) -> dict:
    """Per-year + sub-period-A/B + recency data-quality metrics over the universe."""
    universe_size = len(set(universe_names))
    by_year_rows: dict[int, list] = {}
    by_year_names: dict[int, set] = {}
    by_sub_rows: dict[str, list] = {"A": [], "B": []}
    by_sub_names: dict[str, set] = {"A": set(), "B": set()}

    for tk, rows in rows_by_ticker.items():
        for r in rows or []:
            pe = r.get("period_end_date")
            y = _year(pe)
            if y is not None:
                by_year_rows.setdefault(y, []).append(r)
                by_year_names.setdefault(y, set()).add(tk)
            sub = _subperiod(pe)
            if sub is not None:
                by_sub_rows[sub].append(r)
                by_sub_names[sub].add(tk)

    per_year = {
        str(y): _bucket_metrics(by_year_rows.get(y, []), by_year_names.get(y, set()), universe_size)
        for y in years
    }
    subperiods = {
        s: _bucket_metrics(by_sub_rows[s], by_sub_names[s], universe_size) for s in ("A", "B")
    }

    recent_rows = [r for y in RECENT_YEARS for r in by_year_rows.get(y, [])]
    recent_names = {tk for y in RECENT_YEARS for tk in by_year_names.get(y, set())}
    base_rows = [r for y in BASELINE_YEARS for r in by_year_rows.get(y, [])]
    base_names = {tk for y in BASELINE_YEARS for tk in by_year_names.get(y, set())}
    recency = {
        "recent_years": list(RECENT_YEARS),
        "recent": _bucket_metrics(recent_rows, recent_names, universe_size),
        "baseline_years": list(BASELINE_YEARS),
        "baseline": _bucket_metrics(base_rows, base_names, universe_size),
    }

    return {
        "universe_size": universe_size,
        "factor_relevant_fields": list(FACTOR_FIELDS),
        "excluded_fields": list(EXCLUDED_FIELDS),
        "excluded_fields_note": EXCLUDED_FIELDS_NOTE,
        "per_year": per_year,
        "subperiods": subperiods,
        "recency": recency,
    }


def assess_degradation(report: dict) -> dict:
    """Descriptive degradation call from the A-vs-B deltas (NOT a registration gate). Driven
    by the real-filing rate, OP-input coverage, and mean factor-field coverage. `degrades` is
    True when B is >= MATERIAL_DROP below A on ANY of the three drivers."""
    a, b = report["subperiods"]["A"], report["subperiods"]["B"]
    rf = a["real_filing_rate"] - b["real_filing_rate"]
    op = a["op_input_complete_frac"] - b["op_input_complete_frac"]
    mc = a["mean_field_coverage"] - b["mean_field_coverage"]
    drivers = []
    if rf >= MATERIAL_DROP:
        drivers.append(f"real-filing rate drops {rf:.1%} (A {a['real_filing_rate']:.1%} -> B {b['real_filing_rate']:.1%})")
    if op >= MATERIAL_DROP:
        drivers.append(f"OP-input coverage drops {op:.1%} (A {a['op_input_complete_frac']:.1%} -> B {b['op_input_complete_frac']:.1%})")
    if mc >= MATERIAL_DROP:
        drivers.append(f"mean field coverage drops {mc:.1%} (A {a['mean_field_coverage']:.1%} -> B {b['mean_field_coverage']:.1%})")
    return {
        "material_drop_threshold": MATERIAL_DROP,
        "real_filing_rate_delta_A_minus_B": float(rf),
        "op_input_coverage_delta_A_minus_B": float(op),
        "mean_field_coverage_delta_A_minus_B": float(mc),
        "degrades_post_2020": bool(drivers),
        "drivers": drivers,
    }
