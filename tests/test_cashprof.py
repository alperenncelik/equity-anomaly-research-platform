"""test_cashprof.py -- EXPLORATORY CbOP signal + coverage arithmetic (network-free).

Synthetic fundamentals rows. Asserts operating-profitability + cash-based-OP arithmetic,
year-over-year change zero-fill for absent accrual components, average-total-assets
deflation, and the per-field coverage / CbOP-computable counting. No IO, no network.
"""

import sys

from cashprof.coverage import (
    CBOP_INPUT_FIELDS,
    computable_fraction,
    coverage_report,
    field_presence,
    prior_year_row,
)
from cashprof.signal import (
    average_total_assets,
    cash_based_op,
    cbop_scaled,
    op_scaled,
    operating_profitability,
    yoy_change,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _row(period_end, **kw):
    base = {"period_end_date": period_end, "filing_date": period_end, "filing_date_missing": False}
    base.update(kw)
    return base


# Full t / t-4 pair with hand-computable CbOP = 315 (see arithmetic in the test).
_T4 = _row(
    "2020-06-30",
    total_revenue=900.0, cost_of_revenue=550.0, sga=140.0, research_development=40.0,
    net_receivables=300.0, inventory=200.0, prepaid_expenses=10.0,
    deferred_revenue_current=20.0, deferred_revenue_long_term=40.0,
    accounts_payable=180.0, accrued_expenses=15.0, total_assets=4800.0,
)
_T = _row(
    "2021-06-30",
    total_revenue=1000.0, cost_of_revenue=600.0, sga=150.0, research_development=50.0,
    net_receivables=350.0, inventory=180.0, prepaid_expenses=15.0,
    deferred_revenue_current=30.0, deferred_revenue_long_term=50.0,
    accounts_payable=200.0, accrued_expenses=25.0, total_assets=5200.0,
)


def test_operating_profitability():
    # OP = Rev - COGS - (SG&A - R&D) = 1000 - 600 - (150 - 50) = 300
    op = operating_profitability(_T)
    ok = op == 300.0 and type(op) is float
    # phase-2 rule: missing SG&A -> 0: 1000 - 600 - (0 - 50) = 450
    ok &= operating_profitability({**_T, "sga": None}) == 450.0
    # missing R&D -> 0: 1000 - 600 - (150 - 0) = 250
    ok &= operating_profitability({**_T, "research_development": None}) == 250.0
    # both SG&A and R&D missing -> 0/0: 1000 - 600 = 400
    ok &= operating_profitability({**_T, "sga": None, "research_development": None}) == 400.0
    # Revenue/COGS are NOT zero-filled -> None (never fabricated)
    ok &= operating_profitability({**_T, "total_revenue": None}) is None
    ok &= operating_profitability({**_T, "cost_of_revenue": None}) is None
    check("operating_profitability", ok, f"op={op}")


def test_core_cbop_headline_and_required_components():
    from cashprof.signal import core_cbop, core_cbop_numerator

    # numerator = OP - dAR - dInv + dAP = 300 - 50 - (-20) + 20 = 290; /5000 = 0.058
    num = core_cbop_numerator(_T, _T4)
    ok = num == 290.0 and abs(core_cbop(_T, _T4) - 0.058) < 1e-12
    # a MISSING core current item is NOT zero-filled -> row not CbOP-computable (None)
    ok &= core_cbop_numerator({**_T, "inventory": None}, _T4) is None
    ok &= core_cbop_numerator(_T, {**_T4, "accounts_payable": None}) is None
    ok &= core_cbop({**_T, "net_receivables": None}, _T4) is None
    # structurally-absent components do NOT affect the headline (change fixed at 0)
    ok &= core_cbop_numerator({**_T, "prepaid_expenses": None, "accrued_expenses": None}, _T4) == 290.0
    # OP uncomputable -> None
    ok &= core_cbop_numerator({**_T, "total_revenue": None}, _T4) is None
    # average assets non-positive -> rejected
    ok &= core_cbop({**_T, "total_assets": -1.0}, {**_T4, "total_assets": -1.0}) is None
    check("core_cbop_headline_and_required_components", ok, f"num={num}")


def test_secondary_cbop_deferred_rev_long():
    from cashprof.signal import core_cbop_numerator, secondary_cbop, secondary_cbop_numerator

    # dDeferredRevLong = 50 - 40 = 10 -> secondary numerator = 290 + 10 = 300; /5000 = 0.06
    sec = secondary_cbop_numerator(_T, _T4)
    ok = sec == 300.0 and abs(secondary_cbop(_T, _T4) - 0.06) < 1e-12
    # deferred-rev-long ABSENT -> its change ZERO-FILLED, so secondary == core numerator
    core = core_cbop_numerator(_T, _T4)
    ok &= secondary_cbop_numerator({**_T, "deferred_revenue_long_term": None}, _T4) == core
    # secondary never masks an uncomputable core (missing core item -> None)
    ok &= secondary_cbop_numerator({**_T, "inventory": None}, _T4) is None
    check("secondary_cbop_deferred_rev_long", ok, f"sec={sec} core={core}")


def test_cash_based_op_arithmetic():
    # dAR=+50 dInv=-20 dPrepaid=+5 dDefCur=+10 dDefLT=+10 dPay=+20 dAccrued=+10
    # CbOP = 300 -50 -(-20) -5 +(10+10) +20 +10 = 315
    cb = cash_based_op(_T, _T4)
    ok = cb == 315.0 and type(cb) is float
    # deflate by avg assets = (5200+4800)/2 = 5000 -> 315/5000 = 0.063
    ok &= abs(cbop_scaled(_T, _T4) - 0.063) < 1e-12
    ok &= average_total_assets(_T, _T4) == 5000.0
    # None when OP uncomputable (Revenue/COGS are NOT zero-filled)
    ok &= cash_based_op({**_T, "total_revenue": None}, _T4) is None
    ok &= cbop_scaled({**_T, "total_revenue": None}, _T4) is None
    check("cash_based_op_arithmetic", ok, f"cb={cb} scaled={cbop_scaled(_T, _T4)}")


def test_yoy_change_zero_fill():
    # inventory present both ends -> real change (180 - 200 = -20)
    ok = yoy_change(_T, _T4, "inventory") == -20.0
    # inventory ABSENT at t -> change zero-filled (0.0), NOT fabricated
    ok &= yoy_change({**_T, "inventory": None}, _T4, "inventory") == 0.0
    # absent at t-4 -> also zero-filled
    ok &= yoy_change(_T, {**_T4, "inventory": None}, "inventory") == 0.0
    # and the zero-fill propagates: dropping dInv (-20 contribution +20) lowers CbOP by 20
    ok &= cash_based_op({**_T, "inventory": None}, _T4) == 295.0
    check("yoy_change_zero_fill", ok, "")


def test_op_scaled_control_and_missing_deflator():
    # raw OP control deflated the SAME way: 300/5000 = 0.06
    ok = abs(op_scaled(_T, _T4) - 0.06) < 1e-12
    # missing total assets -> undeflatable -> None
    ok &= op_scaled({**_T, "total_assets": None}, _T4) is None
    ok &= cbop_scaled(_T, {**_T4, "total_assets": None}) is None
    ok &= average_total_assets({**_T, "total_assets": None}, _T4) is None
    check("op_scaled_control_and_missing_deflator", ok, f"op_scaled={op_scaled(_T, _T4)}")


def test_prior_year_row_match():
    rows = [_row("2020-03-31"), _row("2020-06-30"), _row("2021-06-30")]
    # for the 2021-06-30 row, t-365d ~= 2020-06-30 (within tol); 2020-03-31 is too far
    prev = prior_year_row(rows, 2)
    ok = prev is not None and prev["period_end_date"] == "2020-06-30"
    # no earlier row within tolerance -> None
    ok &= prior_year_row(rows, 0) is None
    check("prior_year_row_match", ok, f"prev={prev and prev['period_end_date']}")


def test_field_presence_counts_missing():
    rows_by_ticker = {
        "AAA": [
            _T,  # every CbOP field present
            _row("2021-03-31", total_revenue=1.0, cost_of_revenue=1.0),  # most fields absent
        ]
    }
    cov = field_presence(rows_by_ticker)
    ok = all(f in cov for f in CBOP_INPUT_FIELDS)
    ok &= cov["total_revenue"]["present"] == 2 and cov["total_revenue"]["fraction"] == 1.0
    # sga present in only 1 of 2 name-quarters
    ok &= cov["sga"]["present"] == 1 and abs(cov["sga"]["fraction"] - 0.5) < 1e-12
    # prepaid_expenses present in only 1 of 2 -> the absent one is COUNTED missing
    ok &= cov["prepaid_expenses"]["present"] == 1
    check("field_presence_counts_missing", ok, f"sga={cov['sga']}")


def test_computable_fraction_and_report():
    # AAA: full t and t-4 -> the t row is CbOP-computable; the t-4 row has no prior -> not.
    rows_by_ticker = {"AAA": [_T4, _T]}
    comp = computable_fraction(rows_by_ticker)
    ok = comp["name_quarters"] == 2 and comp["with_prior_year_row"] == 1
    ok &= comp["cbop_computable"] == 1 and abs(comp["fraction_computable"] - 0.5) < 1e-12
    rep = coverage_report(rows_by_ticker)
    ok &= rep["n_tickers"] == 1 and "field_coverage" in rep and "computable" in rep
    check("computable_fraction_and_report", ok, f"comp={comp}")


def test_preflight_cache_not_poisoned_by_keyless_run():
    # A keyless preflight run must NOT persist [] for every symbol, must NOT overwrite a
    # valid existing cache, and a genuine keyed empty response is still representable.
    import json as _json
    import os as _os
    import tempfile as _tf

    from scripts.cashprof_coverage_preflight import _fetch_fundamentals

    class FakeClient:
        def __init__(self, api_key, rows=None):
            self.api_key = api_key
            self._rows = rows or {}

        def get_fundamentals_history(self, tk):
            return self._rows.get(tk, [])  # keyless real client returns [] too

    d = _tf.mkdtemp()
    path = _os.path.join(d, "cache.json")

    # (1) no-key run does NOT persist empty rows (file never written)
    out = _fetch_fundamentals(FakeClient(api_key=""), ["A", "B"], path)
    ok = (not _os.path.exists(path)) and out == {"A": [], "B": []}

    # (2) a valid existing cache SURVIVES a no-key run (unchanged; B/C not persisted)
    with open(path, "w") as f:
        _json.dump({"A": [{"period_end_date": "2020-03-31", "total_revenue": 1.0}]}, f)
    before = open(path).read()
    _fetch_fundamentals(FakeClient(api_key=""), ["A", "B", "C"], path)
    ok &= open(path).read() == before

    # (3) a genuine EMPTY response under a real key IS cached (a valid observation)
    path2 = _os.path.join(d, "cache2.json")
    _fetch_fundamentals(FakeClient(api_key="x", rows={"D": []}), ["D"], path2)
    ok &= _os.path.exists(path2) and _json.load(open(path2)) == {"D": []}
    check("preflight_cache_not_poisoned_by_keyless_run", ok, f"keyless_wrote={_os.path.exists(path)}")


if __name__ == "__main__":
    test_operating_profitability()
    test_core_cbop_headline_and_required_components()
    test_secondary_cbop_deferred_rev_long()
    test_cash_based_op_arithmetic()
    test_yoy_change_zero_fill()
    test_op_scaled_control_and_missing_deflator()
    test_prior_year_row_match()
    test_field_presence_counts_missing()
    test_computable_fraction_and_report()
    test_preflight_cache_not_poisoned_by_keyless_run()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} cashprof checks passed")
    sys.exit(0 if passed == len(results) else 1)
