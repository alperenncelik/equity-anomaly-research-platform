"""test_eodhd_fundamentals_quality.py -- EXPLORATORY EODHD data-quality forensics (network-free).

Synthetic fundamentals panels with a KNOWN post-2020 degradation prove the A/B split, per-field
coverage, filing-date realness, universe/OP-input completeness, and recency metrics detect it;
that structurally-absent fields are excluded from the degradation call; value-sanity flags; and
JSON-safety.
"""

import json
import sys

from cashprof.dataquality import EXCLUDED_FIELDS, analyze_quality, assess_degradation

sys.path.insert(0, ".")
from scripts.eodhd_fundamentals_quality import build_report  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


NAMES = {f"T{i:02d}" for i in range(10)}
_FACTOR = {
    "total_revenue": 1000.0, "cost_of_revenue": 600.0, "gross_profit": 400.0, "total_assets": 5000.0,
    "shares_outstanding": 1000.0, "sga": 100.0, "research_development": 50.0,
    "net_receivables": 300.0, "inventory": 200.0, "accounts_payable": 180.0,
}


def _row(pe, real, full, ta=5000.0):
    r = {"period_end_date": pe, "filing_date": (pe if real else None), "filing_date_missing": not real}
    if full:
        r.update(_FACTOR)
    else:  # sparse: only revenue + assets present (drops cost_of_revenue -> OP-input incomplete)
        r.update({"total_revenue": 1000.0, "total_assets": ta})
    r["total_assets"] = ta
    for f in EXCLUDED_FIELDS:
        r[f] = None  # structurally absent in EODHD
    return r


def _degraded_panel():
    rows: dict[str, list] = {}
    for year in range(2016, 2021):  # A: full + real filing
        for i in range(10):
            rows.setdefault(f"T{i:02d}", []).append(_row(f"{year}-03-31", real=True, full=True))
    for year in range(2021, 2025):  # B: even=full+real, odd=sparse+proxy
        for i in range(10):
            rows.setdefault(f"T{i:02d}", []).append(_row(f"{year}-03-31", real=(i % 2 == 0), full=(i % 2 == 0)))
    for i in range(2):  # recency: 2025 sparse + proxy (few rows)
        rows.setdefault(f"T{i:02d}", []).append(_row("2025-03-31", real=False, full=False))
    return rows


def _stable_panel():
    rows: dict[str, list] = {}
    for year in range(2016, 2025):  # A and B both full + real on the factor fields
        for i in range(10):
            rows.setdefault(f"T{i:02d}", []).append(_row(f"{year}-03-31", real=True, full=True))
    return rows


def test_ab_split_and_degradation_detected():
    rep = analyze_quality(_degraded_panel(), NAMES)
    a, b = rep["subperiods"]["A"], rep["subperiods"]["B"]
    ok = a["real_filing_rate"] == 1.0 and b["real_filing_rate"] < 0.6  # proxy rose in B
    ok &= a["op_input_complete_frac"] == 1.0 and b["op_input_complete_frac"] < 0.6
    ok &= a["mean_field_coverage"] > b["mean_field_coverage"]
    # per-year: 2016 pristine, 2021 mixed
    ok &= rep["per_year"]["2016"]["real_filing_rate"] == 1.0
    ok &= 0.0 < rep["per_year"]["2021"]["real_filing_rate"] < 1.0
    deg = assess_degradation(rep)
    ok &= deg["degrades_post_2020"] is True and len(deg["drivers"]) >= 1
    check("ab_split_and_degradation_detected", ok, f"B rf={b['real_filing_rate']:.2f} op={b['op_input_complete_frac']:.2f}")


def test_recency_staleness_detected():
    rep = analyze_quality(_degraded_panel(), NAMES)
    rec, base = rep["recency"]["recent"], rep["recency"]["baseline"]
    ok = rec["n_rows"] < base["n_rows"]  # 2025-2026 materially sparser
    ok &= rec["real_filing_rate"] < base["real_filing_rate"]
    ok &= rep["recency"]["recent_years"] == [2025, 2026] and rep["recency"]["baseline_years"] == [2015, 2016, 2017, 2018, 2019]
    check("recency_staleness_detected", ok, f"recent_rows={rec['n_rows']} base_rows={base['n_rows']}")


def test_structurally_absent_excluded_from_call():
    # factor fields identical A vs B -> NO degradation, even though the excluded fields are 0% covered.
    rep = analyze_quality(_stable_panel(), NAMES)
    deg = assess_degradation(rep)
    ok = deg["degrades_post_2020"] is False and deg["drivers"] == []
    ok &= "prepaid_expenses" in rep["excluded_fields"] and "prepaid_expenses" not in rep["factor_relevant_fields"]
    ok &= rep["subperiods"]["B"]["excluded_field_coverage"]["accrued_expenses"] == 0.0
    ok &= rep["subperiods"]["B"]["mean_field_coverage"] == rep["subperiods"]["A"]["mean_field_coverage"]  # excluded not in mean
    check("structurally_absent_excluded_from_call", ok, f"drivers={deg['drivers']}")


def test_value_sanity_flags_bad_values():
    rows = {"BAD": [_row("2022-03-31", real=True, full=True, ta=-1.0)], "OK": [_row("2022-06-30", real=True, full=True)]}
    rep = analyze_quality(rows, {"BAD", "OK"})
    vs = rep["subperiods"]["B"]["value_sanity"]
    ok = vs["total_assets_nonpositive_frac"] == 0.5  # 1 of 2 B rows has TA <= 0
    check("value_sanity_flags_bad_values", ok, f"vs={vs}")


def test_build_report_json_safe():
    payload, conclusion = build_report(_degraded_panel(), NAMES, git_commit="abc")
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= all(k in payload for k in ("per_year", "subperiods", "recency", "degradation_assessment"))
    s = json.dumps(payload)  # JSON-safe, native numerics, no default=
    banned = ("GO/NO-GO", "GO-NO-GO", "NO-GO", "PASS", "FAIL", "DSR")
    ok &= isinstance(s, str) and not any(w in conclusion for w in banned)
    check("build_report_json_safe", ok, f"degrades={payload['degradation_assessment']['degrades_post_2020']}")


if __name__ == "__main__":
    test_ab_split_and_degradation_detected()
    test_recency_staleness_detected()
    test_structurally_absent_excluded_from_call()
    test_value_sanity_flags_bad_values()
    test_build_report_json_safe()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} eodhd-data-quality checks passed")
    sys.exit(0 if passed == len(results) else 1)
