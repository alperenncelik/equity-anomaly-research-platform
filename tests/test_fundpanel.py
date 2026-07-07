"""test_fundpanel.py -- OFFLINE tests for the PIT fundamentals panel. Network-free;
synthetic quarterly rows + a fake fetch_fn. The headline test is the leak guard:
as_of never returns a quarter whose knowable_date is after the query date.
"""

from __future__ import annotations

import sys

from fundpanel.panel import (
    FundamentalsPanel,
    build_panel,
    build_panel_from_membership,
    knowable_date,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _row(period_end, filing_date=None, rev=1000.0, cogs=600.0, assets=5000.0):
    return {
        "period_end_date": period_end,
        "filing_date": filing_date,
        "filing_date_missing": filing_date is None,
        "total_revenue": rev,
        "cost_of_revenue": cogs,
        "gross_profit": (rev - cogs) if rev is not None and cogs is not None else None,
        "total_assets": assets,
        "shares_outstanding": 2000.0,
    }


LAG = 90


def test_asof_never_returns_future_filing():
    # Q1 filed 2023-05-01, Q2 filed 2023-08-04. A query between the two must see Q1,
    # never Q2 (whose filing_date is after the query) -- the core leak guard.
    rows = {"AAA": [_row("2023-03-31", "2023-05-01", rev=900.0), _row("2023-06-30", "2023-08-04")]}
    p = FundamentalsPanel(rows, lag_days=LAG)
    before_any = p.as_of("AAA", "2023-04-01")  # nothing knowable yet
    between = p.as_of("AAA", "2023-07-15")  # only Q1 knowable
    after = p.as_of("AAA", "2023-09-01")  # both knowable -> latest = Q2
    ok = (
        before_any is None
        and between["period_end_date"] == "2023-03-31"
        and between["knowable_date"] == "2023-05-01"
        and after["period_end_date"] == "2023-06-30"
    )
    # exhaustive leak check across a date sweep: knowable_date <= query always
    for q in ["2023-01-01", "2023-05-01", "2023-06-15", "2023-08-04", "2024-01-01"]:
        r = p.as_of("AAA", q)
        ok &= r is None or r["knowable_date"] <= q
    check("asof_never_returns_future_filing", ok, f"between={between} after={after}")


def test_proxy_lag_only_when_filing_absent_and_flagged():
    # No filing_date -> knowable = period_end + 90d, flagged is_proxy=True. A real
    # filing_date is used as-is with is_proxy=False.
    kd_missing, proxy = knowable_date(_row("2023-03-31", None), LAG)
    kd_real, real = knowable_date(_row("2023-03-31", "2023-05-01"), LAG)
    p = FundamentalsPanel({"AAA": [_row("2023-03-31", None)]}, lag_days=LAG)
    # 90 days after 2023-03-31 is 2023-06-29
    row = p.as_of("AAA", "2023-06-29")
    too_early = p.as_of("AAA", "2023-06-28")  # one day before the proxy date
    ok = (
        kd_missing == "2023-06-29"
        and proxy is True
        and kd_real == "2023-05-01"
        and real is False
        and row is not None
        and row["filing_date_is_proxy"] is True
        and too_early is None
    )
    check("proxy_lag_only_when_filing_absent_and_flagged", ok, f"kd_missing={kd_missing}")


def test_unanchorable_row_dropped_not_fabricated():
    # A row with neither filing_date nor period_end cannot be placed in time -> dropped.
    p = FundamentalsPanel(
        {"AAA": [_row(None, None), _row("2023-06-30", "2023-08-04")]}, lag_days=LAG
    )
    rows = p.rows_for("AAA")
    ok = len(rows) == 1 and rows[0]["period_end_date"] == "2023-06-30"
    check("unanchorable_row_dropped_not_fabricated", ok, f"rows={len(rows)}")


def test_deterministic_ordering_and_asof_frame():
    # Rows fed out of order come back ascending by knowable_date; as_of_frame maps
    # each ticker (a name with no data -> None, not an error).
    rows = {
        "AAA": [_row("2023-06-30", "2023-08-04"), _row("2023-03-31", "2023-05-01", rev=900.0)],
        "ZZZ": [],
    }
    p = FundamentalsPanel(rows, lag_days=LAG)
    kd_order = [r["knowable_date"] for r in p.rows_for("AAA")]
    frame = p.as_of_frame(["AAA", "ZZZ", "UNKNOWN"], "2023-09-01")
    ok = (
        kd_order == ["2023-05-01", "2023-08-04"]
        and frame["AAA"]["period_end_date"] == "2023-06-30"
        and frame["ZZZ"] is None
        and frame["UNKNOWN"] is None
    )
    check("deterministic_ordering_and_asof_frame", ok, f"order={kd_order}")


class _FakeMembership:
    """Mimics pituniverse.ArmMembership.all_names() -- delisted names INCLUDED."""

    def __init__(self, names):
        self._names = set(names)

    def all_names(self):
        return set(self._names)


def test_build_panel_survivorship_free_and_fetch_failure_isolated():
    # DEAD is delisted but present in membership.all_names() -> included in the
    # panel. A ticker whose fetch raises degrades to [] without sinking the build.
    data = {
        "AAA": [_row("2023-06-30", "2023-08-04")],
        "DEAD": [_row("2022-03-31", "2022-05-02")],  # delisted name, still fetched
    }

    def fetch(t):
        if t == "BOOM":
            raise RuntimeError("simulated fetch failure")
        return data.get(t, [])

    membership = _FakeMembership(["AAA", "DEAD", "BOOM"])
    p = build_panel_from_membership(fetch, membership, lag_days=LAG)
    ok = (
        p.as_of("DEAD", "2023-01-01")["period_end_date"] == "2022-03-31"
        and p.as_of("AAA", "2023-09-01") is not None
        and p.as_of("BOOM", "2023-09-01") is None  # fetch failed -> empty, not crash
        and set(p.tickers()) == {"AAA", "DEAD", "BOOM"}
    )
    check("build_panel_survivorship_free_and_fetch_failure_isolated", ok, f"tickers={p.tickers()}")


def test_default_lag_from_settings():
    # With no explicit lag, the panel reads the committed config default (90).
    p = build_panel(lambda t: [_row("2023-03-31", None)], ["AAA"])
    ok = p.lag_days == 90 and p.as_of("AAA", "2023-06-29") is not None
    check("default_lag_from_settings", ok, f"lag={p.lag_days}")


if __name__ == "__main__":
    test_asof_never_returns_future_filing()
    test_proxy_lag_only_when_filing_absent_and_flagged()
    test_unanchorable_row_dropped_not_fabricated()
    test_deterministic_ordering_and_asof_frame()
    test_build_panel_survivorship_free_and_fetch_failure_isolated()
    test_default_lag_from_settings()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} fundpanel checks passed")
    sys.exit(0 if passed == len(results) else 1)
