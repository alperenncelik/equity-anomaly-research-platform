"""test_diagnose_eodhd_fundamentals.py -- network-free tests for the read-only
fundamentals probe's PURE summary. No HTTP, no key, no writes.
"""

from __future__ import annotations

import sys

from scripts.diagnose_eodhd_fundamentals import probe, summarize

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _row(period_end, filing_date, **overrides):
    row = {
        "period_end_date": period_end,
        "filing_date": filing_date,
        "filing_date_missing": filing_date is None,
        "total_revenue": 1000.0,
        "cost_of_revenue": 600.0,
        "gross_profit": 400.0,
        "total_assets": 5000.0,
        "shares_outstanding": 2000.0,
    }
    row.update(overrides)
    return row


def test_summarize_counts_filing_proxy_and_coverage():
    rows = [
        _row("2023-03-31", None, gross_profit=None),  # proxy + gross_profit missing
        _row("2023-06-30", "2023-08-04"),  # real filing
    ]
    s = summarize("AAA", rows)
    ok = (
        s["n_quarters"] == 2
        and s["with_real_filing_date"] == 1
        and s["proxy_needed"] == 1
        and s["pct_real_filing_date"] == 0.5
        and s["earliest_period"] == "2023-03-31"
        and s["latest_period"] == "2023-06-30"
        and s["line_item_coverage"]["gross_profit"] == 1  # only one quarter has it
        and s["line_item_coverage"]["total_revenue"] == 2
        and s["missing_line_items"] == []
    )
    check("summarize_counts_filing_proxy_and_coverage", ok, f"summary={s}")


def test_summarize_empty_is_reported_not_fabricated():
    s = summarize("ZZZ", [])
    ok = (
        s["n_quarters"] == 0
        and s["pct_real_filing_date"] is None
        and s["earliest_period"] is None
        and s["missing_line_items"] == list(s["line_item_coverage"].keys())
        and s["sample_first_row"] is None
    )
    check("summarize_empty_is_reported_not_fabricated", ok, f"summary={s}")


def test_probe_uses_client_and_never_raises():
    class FakeClient:
        def get_fundamentals_history(self, ticker):
            return [_row("2023-06-30", "2023-08-04")]

    class BoomClient:
        def get_fundamentals_history(self, ticker):
            raise RuntimeError("boom")

    good = probe(FakeClient(), "AAA")
    bad = probe(BoomClient(), "AAA")
    ok = good["n_quarters"] == 1 and bad["n_quarters"] == 0 and "error" in bad
    check("probe_uses_client_and_never_raises", ok, f"good={good['n_quarters']} bad={bad}")


if __name__ == "__main__":
    test_summarize_counts_filing_proxy_and_coverage()
    test_summarize_empty_is_reported_not_fabricated()
    test_probe_uses_client_and_never_raises()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} fundamentals-probe checks passed")
    sys.exit(0 if passed == len(results) else 1)
