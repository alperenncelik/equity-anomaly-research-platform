"""test_insider_preflight.py -- SEC Form-4 insider coverage preflight (network-free).

Covers the PURE helpers (EDGAR DD-MON-YYYY dates, the free-text issuer-symbol field, the
'_oldN' superseded-ticker marker, month ranges, nearest-rank quantiles, the monthly P-buy
breadth series, NON-OVERLAPPING 30-day cluster counting, PIT gaps) and the quarter aggregator
driven by a SYNTHETIC in-memory ZIP built to the real schema. No HTTP, no cache reads: the
download/discovery layer is never exercised here.
"""

from __future__ import annotations

import io
import sys
import zipfile
from collections import Counter
from datetime import date

sys.path.insert(0, ".")
from scripts.preflight_insider_coverage import (  # noqa: E402
    Accumulator,
    aggregate_quarter,
    build_symbol_index,
    cluster_events,
    first_populated_month,
    month_range,
    monthly_breadth_series,
    normalize_symbols,
    parse_edgar_date,
    pit_gap_days,
    quantiles,
    quantiles_from_histogram,
    quarter_sort_key,
    universe_base_code,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# -- pure helpers --------------------------------------------------------------------------
def test_parse_edgar_date():
    check("date DD-MON-YYYY", parse_edgar_date("31-MAR-2015") == date(2015, 3, 31))
    check("date lowercase month", parse_edgar_date("01-jan-2020") == date(2020, 1, 1))
    check("date ISO fallback", parse_edgar_date("2019-07-04") == date(2019, 7, 4))
    check("date empty -> None", parse_edgar_date("") is None)
    check("date None -> None", parse_edgar_date(None) is None)
    check("date junk -> None", parse_edgar_date("not-a-date") is None)
    check("date impossible -> None", parse_edgar_date("31-FEB-2015") is None,
          "Feb 31 must not silently roll over into March")


def test_normalize_symbols():
    check("sym simple", normalize_symbols("AAPL") == ["AAPL"])
    check("sym lowercase upcased", normalize_symbols(" aapl ") == ["AAPL"])
    check("sym comma pair", normalize_symbols("GEF, GEF-B") == ["GEF", "GEF-B"],
          "the real field really does carry two symbols in one cell")
    check("sym decorated kept as-is", normalize_symbols("PCG-PREF") == ["PCG-PREF"],
          "must NOT invent the base ticker 'PCG' -- that would fabricate a mapping")
    check("sym NONE dropped", normalize_symbols("NONE") == [])
    check("sym blank dropped", normalize_symbols("   ") == [])
    check("sym None dropped", normalize_symbols(None) == [])
    check("sym junk dropped", normalize_symbols("!!!") == [])


def test_universe_base_code():
    check("old1 stripped", universe_base_code("LB_old1") == "LB")
    check("old2 stripped", universe_base_code("WOLF_old2") == "WOLF")
    check("plain untouched", universe_base_code("AAPL") == "AAPL")
    check("inner 'old' kept", universe_base_code("GOLD") == "GOLD",
          "only the _oldN SUFFIX is a marker; 'GOLD' is a real ticker")


def test_month_range_and_quantiles():
    check("month range short", month_range("2015-11", "2016-02") ==
          ["2015-11", "2015-12", "2016-01", "2016-02"], "must roll the year over")
    check("month range single", month_range("2020-05", "2020-05") == ["2020-05"])
    check("month range inverted -> empty", month_range("2020-05", "2020-04") == [])
    q = quantiles([1, 2, 3, 4], qs=(0.5,))
    check("quantile median", q["p50"] == 2 and q["n"] == 4, str(q))
    empty = quantiles([], qs=(0.5, 0.9))
    check("quantile empty safe", empty["n"] == 0 and empty["p50"] is None and
          empty["p90"] is None, str(empty))
    check("quantile ignores None", quantiles([None, 5, None], qs=(0.5,))["n"] == 1)


def test_quantiles_from_histogram():
    # identical statistic to quantiles(), computed from {value: count}
    for xs in ([1, 2, 3, 4], [5], [-3, -1, 0, 0, 7, 7, 7], list(range(20))):
        hist = Counter(xs)
        a = quantiles(xs, qs=(0.25, 0.5, 0.9))
        b = quantiles_from_histogram(hist, qs=(0.25, 0.5, 0.9))
        check(f"histogram quantiles match list ({xs[:4]}...)", a == b, f"{a} vs {b}")
    empty = quantiles_from_histogram(Counter(), qs=(0.5,))
    check("histogram quantiles empty safe", empty["n"] == 0 and empty["p50"] is None, str(empty))
    check("histogram keeps negative gaps",
          quantiles_from_histogram(Counter([-5, -5, 100]), qs=(0.5,))["p50"] == -5,
          "negative PIT gaps are data bugs we must still see in the distribution")


class _WindowMembership:
    """Members only from 2016-01 onward -- mimics snapshots starting mid-window."""

    def members_on(self, date_iso: str):
        return frozenset({"AAA"}) if date_iso >= "2016-01-01" else frozenset()


def test_first_populated_month():
    months = month_range("2015-01", "2016-06")
    check("first populated month found",
          first_populated_month(_WindowMembership(), months) == "2016-01")
    check("first populated month none",
          first_populated_month(_WindowMembership(), month_range("2015-01", "2015-06")) is None,
          "an all-empty window must report None, not silently pick month 0")


def test_monthly_breadth_series():
    pairs = {("AAA", "2015-01"), ("BBB", "2015-01"), ("AAA", "2015-01"), ("CCC", "2015-03")}
    months = month_range("2015-01", "2015-03")
    series = monthly_breadth_series(pairs, months)
    check("breadth counts distinct", series == [2, 0, 1], str(series))
    check("breadth keeps real zeros", len(series) == len(months),
          "an empty month is a real zero and must stay in the median input")


def test_cluster_events():
    # two DISTINCT owners inside 30 days -> one event
    ev = [(date(2020, 1, 1), "O1"), (date(2020, 1, 10), "O2")]
    check("cluster fires on 2 owners", cluster_events(ev) == 1)
    # same owner twice is NOT a cluster
    check("cluster needs distinct owners",
          cluster_events([(date(2020, 1, 1), "O1"), (date(2020, 1, 10), "O1")]) == 0)
    # outside the window -> no event
    check("cluster respects window",
          cluster_events([(date(2020, 1, 1), "O1"), (date(2020, 3, 1), "O2")]) == 0)
    # boundary: exactly 30 days apart is INSIDE (<=)
    check("cluster boundary inclusive",
          cluster_events([(date(2020, 1, 1), "O1"), (date(2020, 1, 31), "O2")]) == 1)
    # non-overlapping: 4 buys in 2 separated pairs -> 2 events, not 3
    ev2 = [(date(2020, 1, 1), "O1"), (date(2020, 1, 5), "O2"),
           (date(2020, 6, 1), "O3"), (date(2020, 6, 5), "O4")]
    check("cluster non-overlapping", cluster_events(ev2) == 2, str(cluster_events(ev2)))
    # a dense burst of 3 owners inside one window counts ONCE
    ev3 = [(date(2020, 1, 1), "O1"), (date(2020, 1, 2), "O2"), (date(2020, 1, 3), "O3")]
    check("cluster dense burst counts once", cluster_events(ev3) == 1)
    check("cluster empty", cluster_events([]) == 0)


def test_pit_gap_days():
    check("gap positive", pit_gap_days(date(2020, 1, 10), date(2020, 1, 8)) == 2)
    check("gap negative surfaced", pit_gap_days(date(2020, 1, 1), date(2020, 1, 5)) == -4,
          "a negative gap is a data bug we must SEE, not clamp")
    check("gap missing filing", pit_gap_days(None, date(2020, 1, 5)) is None)
    check("gap missing trans", pit_gap_days(date(2020, 1, 5), None) is None)


def test_quarter_sort_key():
    check("quarter key", quarter_sort_key("2015q1") == (2015, 1))
    check("quarter ordering",
          sorted(["2016q1", "2015q4", "2015q1"], key=quarter_sort_key) ==
          ["2015q1", "2015q4", "2016q1"])
    bad = False
    try:
        quarter_sort_key("2015q5")
    except ValueError:
        bad = True
    check("quarter key rejects junk", bad, "q5 must raise, not silently parse")


# -- aggregator against a synthetic ZIP built to the real schema ----------------------------
SUB_COLS = ["ACCESSION_NUMBER", "FILING_DATE", "PERIOD_OF_REPORT", "DATE_OF_ORIG_SUB",
            "NO_SECURITIES_OWNED", "NOT_SUBJECT_SEC16", "FORM3_HOLDINGS_REPORTED",
            "FORM4_TRANS_REPORTED", "DOCUMENT_TYPE", "ISSUERCIK", "ISSUERNAME",
            "ISSUERTRADINGSYMBOL", "REMARKS"]
OWN_COLS = ["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNERNAME", "RPTOWNER_RELATIONSHIP"]
TX_COLS = ["ACCESSION_NUMBER", "NONDERIV_TRANS_SK", "SECURITY_TITLE", "TRANS_DATE",
           "TRANS_CODE", "TRANS_SHARES", "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD",
           "DIRECT_INDIRECT_OWNERSHIP"]


def _tsv(cols, rows) -> str:
    out = ["\t".join(cols)]
    for r in rows:
        out.append("\t".join(str(r.get(c, "")) for c in cols))
    return "\n".join(out) + "\n"


def _zip(sub_rows, own_rows, tx_rows) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", _tsv(SUB_COLS, sub_rows))
        z.writestr("REPORTINGOWNER.tsv", _tsv(OWN_COLS, own_rows))
        z.writestr("NONDERIV_TRANS.tsv", _tsv(TX_COLS, tx_rows))
    buf.seek(0)
    return zipfile.ZipFile(buf)


class _Membership:
    """Stand-in for pituniverse ArmMembership: AAA is a member from 2020-01-01, ZZZ never."""

    def is_member(self, code: str, date_iso: str) -> bool:
        return code == "AAA" and date_iso >= "2020-01-01"


def test_aggregate_quarter_core():
    sub_rows = [
        # matched, original Form 4
        {"ACCESSION_NUMBER": "a1", "FILING_DATE": "10-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERCIK": "0000001", "ISSUERTRADINGSYMBOL": "AAA"},
        # an AMENDMENT: must be excluded from the headline and counted separately
        {"ACCESSION_NUMBER": "a2", "FILING_DATE": "11-JAN-2020", "DOCUMENT_TYPE": "4/A",
         "ISSUERCIK": "0000001", "ISSUERTRADINGSYMBOL": "AAA"},
        # a Form 3: not a transaction form, ignored entirely
        {"ACCESSION_NUMBER": "a3", "FILING_DATE": "12-JAN-2020", "DOCUMENT_TYPE": "3",
         "ISSUERCIK": "0000001", "ISSUERTRADINGSYMBOL": "AAA"},
        # issuer outside our universe -> counted as unmapped, never as coverage
        {"ACCESSION_NUMBER": "a4", "FILING_DATE": "13-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERCIK": "0000009", "ISSUERTRADINGSYMBOL": "NOTINUNIV"},
        # delisted-group name, and a PIT-INELIGIBLE name (ZZZ is never a member)
        {"ACCESSION_NUMBER": "a5", "FILING_DATE": "20-FEB-2020", "DOCUMENT_TYPE": "4",
         "ISSUERCIK": "0000002", "ISSUERTRADINGSYMBOL": "ZZZ"},
    ]
    own_rows = [
        {"ACCESSION_NUMBER": "a1", "RPTOWNERCIK": "111"},
        {"ACCESSION_NUMBER": "a4", "RPTOWNERCIK": "444"},
        {"ACCESSION_NUMBER": "a5", "RPTOWNERCIK": "555"},
    ]
    tx_rows = [
        # P buy, in universe, PIT-eligible
        {"ACCESSION_NUMBER": "a1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "100.0", "TRANS_PRICEPERSHARE": "10.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        # S sale, same filing -> counts in the code distribution but is not a P-buy
        {"ACCESSION_NUMBER": "a1", "TRANS_DATE": "09-JAN-2020", "TRANS_CODE": "S",
         "TRANS_SHARES": "50.0", "TRANS_PRICEPERSHARE": "11.0",
         "TRANS_ACQUIRED_DISP_CD": "D", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        # belongs to the AMENDMENT -> must not be aggregated at all
        {"ACCESSION_NUMBER": "a2", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "100.0", "TRANS_PRICEPERSHARE": "10.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        # out-of-universe issuer -> must not be aggregated
        {"ACCESSION_NUMBER": "a4", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "1.0", "TRANS_PRICEPERSHARE": "1.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        # ZZZ P-buy: in the universe list, but NOT a PIT member -> union basis only
        {"ACCESSION_NUMBER": "a5", "TRANS_DATE": "18-FEB-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "7.0", "TRANS_PRICEPERSHARE": "3.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "I"},
    ]
    acc = Accumulator()
    sym_to_codes, n_old = build_symbol_index(["AAA", "ZZZ"])
    stats = aggregate_quarter(_zip(sub_rows, own_rows, tx_rows), acc, sym_to_codes,
                              {"AAA": False, "ZZZ": True}, _Membership())

    check("agg counts all submissions", stats["submissions_total"] == 5, str(stats))
    check("agg excludes amendments", stats["form4_amendments_excluded"] == 1, str(stats))
    check("agg form4 primary only", stats["form4_primary"] == 3,
          "a1, a4, a5 are DOCUMENT_TYPE '4'; the Form 3 and the 4/A are not")
    check("agg unmapped issuer tracked", acc.n_sub_unmapped == 1,
          "NOTINUNIV must be counted as unmapped, not silently dropped")
    check("agg join coverage is filing-based", acc.filing_matched_codes == {"AAA", "ZZZ"},
          f"both codes filed a Form 4; the join must count ZZZ even though its P-buy is "
          f"PIT-ineligible, got {acc.filing_matched_codes}")
    check("agg in-universe tx only", acc.n_tx_inuniverse == 3, str(acc.n_tx_inuniverse))
    check("agg code distribution", dict(acc.code_dist) == {"P": 2, "S": 1}, str(acc.code_dist))
    check("agg amendment tx excluded", acc.code_dist["P"] == 2,
          "the 4/A duplicate P must NOT inflate the buy count")

    check("agg PIT gate drops non-member", acc.pbuy_name_month == {("AAA", "2020-01")},
          str(acc.pbuy_name_month))
    check("agg union basis keeps both",
          acc.pbuy_name_month_union == {("AAA", "2020-01"), ("ZZZ", "2020-02")},
          str(acc.pbuy_name_month_union))
    check("agg owner id attached", acc.pbuy_events["AAA"] == [(date(2020, 1, 8), "111")],
          str(acc.pbuy_events))
    check("agg group split", dict(acc.pbuy_by_group) == {"alive": 1}, str(acc.pbuy_by_group))
    check("agg pit gap computed", dict(acc.pit_gaps) == {2: 2, 1: 1}, str(acc.pit_gaps))
    check("agg no false negatives", acc.n_pit_negative == 0)
    check("agg old-marker count", n_old == 0)


def test_aggregate_quarter_flags_bad_data():
    """A filing dated BEFORE its transaction is a real EDGAR data bug: surface it, never fix."""
    sub_rows = [{"ACCESSION_NUMBER": "b1", "FILING_DATE": "01-JAN-2020", "DOCUMENT_TYPE": "4",
                 "ISSUERCIK": "0000001", "ISSUERTRADINGSYMBOL": "AAA"}]
    own_rows = [{"ACCESSION_NUMBER": "b1", "RPTOWNERCIK": "111"}]
    tx_rows = [
        {"ACCESSION_NUMBER": "b1", "TRANS_DATE": "05-JAN-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "1.0", "TRANS_PRICEPERSHARE": "1.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        # missing transaction date -> no gap, and must NOT become a P-buy
        {"ACCESSION_NUMBER": "b1", "TRANS_DATE": "", "TRANS_CODE": "P",
         "TRANS_SHARES": "", "TRANS_PRICEPERSHARE": "",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
    ]
    acc = Accumulator()
    sym_to_codes, _ = build_symbol_index(["AAA"])
    aggregate_quarter(_zip(sub_rows, own_rows, tx_rows), acc, sym_to_codes,
                      {"AAA": False}, _Membership())
    check("bad data: negative gap flagged", acc.n_pit_negative == 1, str(acc.pit_gaps))
    check("bad data: missing gap counted", acc.n_pit_missing == 1, str(acc.n_pit_missing))
    check("bad data: null field counted", acc.null_tx["TRANS_DATE"] == 1, str(dict(acc.null_tx)))
    # Two P rows are present but only the DATED one may become a buy: the dateless row has no
    # month to fall into, so admitting it would silently invent a breadth observation.
    check("bad data: both P rows seen in code dist", acc.code_dist["P"] == 2,
          str(dict(acc.code_dist)))
    check("bad data: dateless P not a buy", acc.pbuy_events["AAA"] == [(date(2020, 1, 5), "111")],
          f"only the dated P may enter the series, got {acc.pbuy_events['AAA']}")
    check("bad data: breadth has the dated P only", acc.pbuy_name_month == {("AAA", "2020-01")},
          str(acc.pbuy_name_month))


def test_aggregate_quarter_flags_implausible_year():
    """EDGAR really contains two-digit-year TRANS_DATEs ('05-JAN-15' -> year 15 AD). They must be
    COUNTED as bugs and kept out of the breadth window, never repaired into 2015."""
    sub_rows = [{"ACCESSION_NUMBER": "d1", "FILING_DATE": "10-JAN-2020", "DOCUMENT_TYPE": "4",
                 "ISSUERCIK": "0000001", "ISSUERTRADINGSYMBOL": "AAA"}]
    own_rows = [{"ACCESSION_NUMBER": "d1", "RPTOWNERCIK": "111"}]
    tx_rows = [
        {"ACCESSION_NUMBER": "d1", "TRANS_DATE": "05-JAN-15", "TRANS_CODE": "P",
         "TRANS_SHARES": "1.0", "TRANS_PRICEPERSHARE": "1.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        {"ACCESSION_NUMBER": "d1", "TRANS_DATE": "05-JAN-1987", "TRANS_CODE": "P",
         "TRANS_SHARES": "1.0", "TRANS_PRICEPERSHARE": "1.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
        {"ACCESSION_NUMBER": "d1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P",
         "TRANS_SHARES": "1.0", "TRANS_PRICEPERSHARE": "1.0",
         "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"},
    ]
    acc = Accumulator()
    sym_to_codes, _ = build_symbol_index(["AAA"])
    aggregate_quarter(_zip(sub_rows, own_rows, tx_rows), acc, sym_to_codes,
                      {"AAA": False}, _Membership())
    check("bad year counted", dict(acc.bad_trans_year) == {15: 1, 1987: 1},
          str(dict(acc.bad_trans_year)))
    check("bad year not repaired", acc.tx_by_year[15] == 1 and acc.tx_by_year[2015] == 0,
          "year 15 must stay year 15 -- coercing it to 2015 would invent a date")
    check("bad year excluded from breadth window",
          monthly_breadth_series(acc.pbuy_name_month, month_range("2020-01", "2020-01")) == [1],
          "only the 2020 buy may land in the reported window")


def test_aggregate_quarter_multi_symbol_cell():
    """'GEF, GEF-B' in one cell must map to BOTH universe codes, not be dropped."""
    sub_rows = [{"ACCESSION_NUMBER": "c1", "FILING_DATE": "10-JAN-2020", "DOCUMENT_TYPE": "4",
                 "ISSUERCIK": "0000003", "ISSUERTRADINGSYMBOL": "GEF, GEF-B"}]
    own_rows = [{"ACCESSION_NUMBER": "c1", "RPTOWNERCIK": "777"}]
    tx_rows = [{"ACCESSION_NUMBER": "c1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P",
                "TRANS_SHARES": "5.0", "TRANS_PRICEPERSHARE": "2.0",
                "TRANS_ACQUIRED_DISP_CD": "A", "DIRECT_INDIRECT_OWNERSHIP": "D"}]

    class _All:
        def is_member(self, code, date_iso):
            return True

    acc = Accumulator()
    sym_to_codes, _ = build_symbol_index(["GEF", "GEF-B"])
    aggregate_quarter(_zip(sub_rows, own_rows, tx_rows), acc, sym_to_codes,
                      {"GEF": False, "GEF-B": False}, _All())
    check("multi-symbol cell maps both",
          acc.pbuy_name_month == {("GEF", "2020-01"), ("GEF-B", "2020-01")},
          str(acc.pbuy_name_month))


def test_symbol_index_reused_ticker():
    """A reused ticker maps ONE EDGAR symbol to BOTH universe episodes; the PIT gate picks."""
    idx, n_old = build_symbol_index(["LB", "LB_old1", "AAPL"])
    check("index merges reused ticker", idx["LB"] == {"LB", "LB_old1"}, str(idx["LB"]))
    check("index counts old markers", n_old == 1, str(n_old))
    check("index plain name", idx["AAPL"] == {"AAPL"})


if __name__ == "__main__":
    test_parse_edgar_date()
    test_normalize_symbols()
    test_universe_base_code()
    test_month_range_and_quantiles()
    test_quantiles_from_histogram()
    test_first_populated_month()
    test_monthly_breadth_series()
    test_cluster_events()
    test_pit_gap_days()
    test_quarter_sort_key()
    test_aggregate_quarter_core()
    test_aggregate_quarter_flags_bad_data()
    test_aggregate_quarter_flags_implausible_year()
    test_aggregate_quarter_multi_symbol_cell()
    test_symbol_index_reused_ticker()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} insider-preflight checks passed")
    sys.exit(0 if passed == len(results) else 1)
