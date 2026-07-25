"""test_insiderbt.py -- EXPLORATORY insider cluster-buy event study (network-free).

Fixture-driven. Covers: the cluster -> event-date -> entry-date chain; agreement between
insiderbt's detail scan and the preflight's tested cluster counter (the thing that pins the two
definitions together); the PIT universe gate; the adjusted-open entry reconstruction; and the
delisting/stale-price exit path. No HTTP: prices come from a synthetic bar provider, and the
EDGAR reader is driven by an in-memory ZIP built to the real schema.
"""

from __future__ import annotations

import sys
import zipfile
from datetime import date, timedelta

sys.path.insert(0, ".")
from insiderbt.car import build_car_rows  # noqa: E402
from insiderbt.engine import STALE_EXIT_DAYS, InsiderBacktester  # noqa: E402
from insiderbt.events import (  # noqa: E402
    InsiderEvent,
    MissingQuarter,
    build_events,
    cluster_event_details,
    collect_pbuys,
)
from peadmc.costs import ADVCostModel  # noqa: E402
from scripts.preflight_insider_coverage import cluster_events  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


D = date


# -- cluster -> event date ------------------------------------------------------
def test_cluster_detail_matches_preflight_counts():
    """The detail scan must fire on exactly the same windows the preflight's tested counter does.
    This is what guarantees the study measures the signal the preflight measured."""
    cases = [
        [],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 1, 10), "O2", D(2020, 1, 11))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 1, 10), "O1", D(2020, 1, 11))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 3, 1), "O2", D(2020, 3, 2))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 1, 31), "O2", D(2020, 2, 1))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 1, 5), "O2", D(2020, 1, 6)),
         (D(2020, 6, 1), "O3", D(2020, 6, 2)), (D(2020, 6, 5), "O4", D(2020, 6, 6))],
        [(D(2020, 1, 1), "O1", D(2020, 1, 2)), (D(2020, 1, 2), "O2", D(2020, 1, 3)),
         (D(2020, 1, 3), "O3", D(2020, 1, 4))],
    ]
    for i, ev in enumerate(cases):
        n_detail = len(cluster_event_details(ev))
        n_pre = cluster_events([(d, o) for d, o, _f in ev])
        check(f"cluster detail == preflight count (case {i})", n_detail == n_pre,
              f"detail {n_detail} vs preflight {n_pre}")


def test_event_date_is_max_filing_of_first_two_owners():
    """The completing buy's own filing can PRECEDE the first owner's filing (delinquent filer).
    Trading then would use information that was not yet public, so the event date is the MAX."""
    ev = [(D(2020, 1, 1), "O1", D(2020, 2, 20)),   # filed LATE
          (D(2020, 1, 10), "O2", D(2020, 1, 12))]  # completing buy, filed earlier
    out = cluster_event_details(ev)
    check("one cluster found", len(out) == 1, str(out))
    check("event date is the later filing", out[0]["event_date"] == D(2020, 2, 20),
          f"got {out[0]['event_date']} -- must not be the completing buy's 2020-01-12")
    check("owner count", out[0]["n_owners"] == 2)


def test_event_date_none_when_filing_missing():
    ev = [(D(2020, 1, 1), "O1", None), (D(2020, 1, 10), "O2", D(2020, 1, 12))]
    out = cluster_event_details(ev)
    check("missing filing -> event_date None", out and out[0]["event_date"] is None,
          "a cluster with an unfiled quorum buy cannot be dated; caller drops+counts it")


def test_third_owner_does_not_extend_event_date():
    """Only the first two distinct owners form the quorum; a later third owner inside the window
    must not push the knowable date out."""
    ev = [(D(2020, 1, 1), "O1", D(2020, 1, 3)), (D(2020, 1, 5), "O2", D(2020, 1, 7)),
          (D(2020, 1, 20), "O3", D(2020, 1, 25))]
    out = cluster_event_details(ev)
    check("quorum of two dates the event", out[0]["event_date"] == D(2020, 1, 7),
          f"got {out[0]['event_date']}")
    check("but all window buys are counted", out[0]["n_buys"] == 3, str(out[0]))


# -- EDGAR reader + PIT gate ----------------------------------------------------
SUB_COLS = ["ACCESSION_NUMBER", "FILING_DATE", "PERIOD_OF_REPORT", "DOCUMENT_TYPE",
            "ISSUERCIK", "ISSUERNAME", "ISSUERTRADINGSYMBOL"]
OWN_COLS = ["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNERNAME"]
TX_COLS = ["ACCESSION_NUMBER", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES",
           "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD", "DIRECT_INDIRECT_OWNERSHIP"]


def _tsv(cols, rows):
    return "\n".join(["\t".join(cols)] +
                     ["\t".join(str(r.get(c, "")) for c in cols) for r in rows]) + "\n"


def _write_quarter_zip(tmpdir, quarter, sub, own, tx):
    import os
    os.makedirs(tmpdir, exist_ok=True)
    path = os.path.join(tmpdir, f"{quarter}_form345.zip")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("SUBMISSION.tsv", _tsv(SUB_COLS, sub))
        z.writestr("REPORTINGOWNER.tsv", _tsv(OWN_COLS, own))
        z.writestr("NONDERIV_TRANS.tsv", _tsv(TX_COLS, tx))
    return path


class _Membership:
    """AAA is a member all along; LATE only from 2020-04-01; NEVER never is."""

    def all_names(self):
        return {"AAA", "LATE", "NEVER"}

    def is_member(self, code, date_iso):
        if code == "AAA":
            return True
        if code == "LATE":
            return str(date_iso)[:10] >= "2020-04-01"
        return False


def test_collect_pbuys_and_pit_gate(tmp_path):
    d = str(tmp_path / "edgar")
    sub = [
        {"ACCESSION_NUMBER": "a1", "FILING_DATE": "12-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERTRADINGSYMBOL": "AAA"},
        {"ACCESSION_NUMBER": "a2", "FILING_DATE": "13-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERTRADINGSYMBOL": "AAA"},
        # amendment -> excluded entirely
        {"ACCESSION_NUMBER": "a3", "FILING_DATE": "14-JAN-2020", "DOCUMENT_TYPE": "4/A",
         "ISSUERTRADINGSYMBOL": "AAA"},
        # NEVER is in the universe list but never a PIT member
        {"ACCESSION_NUMBER": "n1", "FILING_DATE": "12-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERTRADINGSYMBOL": "NEVER"},
        {"ACCESSION_NUMBER": "n2", "FILING_DATE": "13-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERTRADINGSYMBOL": "NEVER"},
        # out-of-universe issuer
        {"ACCESSION_NUMBER": "z1", "FILING_DATE": "12-JAN-2020", "DOCUMENT_TYPE": "4",
         "ISSUERTRADINGSYMBOL": "OTHER"},
    ]
    own = [{"ACCESSION_NUMBER": "a1", "RPTOWNERCIK": "111"},
           {"ACCESSION_NUMBER": "a2", "RPTOWNERCIK": "222"},
           {"ACCESSION_NUMBER": "a3", "RPTOWNERCIK": "333"},
           {"ACCESSION_NUMBER": "n1", "RPTOWNERCIK": "444"},
           {"ACCESSION_NUMBER": "n2", "RPTOWNERCIK": "555"},
           {"ACCESSION_NUMBER": "z1", "RPTOWNERCIK": "666"}]
    tx = [
        {"ACCESSION_NUMBER": "a1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P"},
        {"ACCESSION_NUMBER": "a2", "TRANS_DATE": "09-JAN-2020", "TRANS_CODE": "P"},
        # a SALE must never enter the buy set
        {"ACCESSION_NUMBER": "a2", "TRANS_DATE": "09-JAN-2020", "TRANS_CODE": "S"},
        # amendment P -> excluded
        {"ACCESSION_NUMBER": "a3", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P"},
        # implausible year -> dropped as a filer typo, counted
        {"ACCESSION_NUMBER": "a1", "TRANS_DATE": "08-JAN-15", "TRANS_CODE": "P"},
        {"ACCESSION_NUMBER": "n1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P"},
        {"ACCESSION_NUMBER": "n2", "TRANS_DATE": "09-JAN-2020", "TRANS_CODE": "P"},
        {"ACCESSION_NUMBER": "z1", "TRANS_DATE": "08-JAN-2020", "TRANS_CODE": "P"},
    ]
    _write_quarter_zip(d, "2020q1", sub, own, tx)

    buys, stats = collect_pbuys(d, "2020-01-01", "2020-03-31",
                               universe_codes=["AAA", "LATE", "NEVER"])
    check("only P buys collected", sorted(buys) == ["AAA", "NEVER"], str(sorted(buys)))
    check("sale excluded", len(buys["AAA"]) == 2, str(buys["AAA"]))
    check("amendment excluded", stats["amendments_skipped"] == 1, str(stats))
    check("bad year dropped+counted", stats["dropped_bad_year"] == 1, str(stats))
    check("out-of-universe counted", stats["unmapped_submissions"] == 1, str(stats))

    events, ev_stats = build_events(_Membership(), {"NEVER": True}, d, "2020-01-01", "2020-03-31")
    check("PIT gate drops non-member issuer", [e.ticker for e in events] == ["AAA"],
          str([(e.ticker, e.event_date_iso) for e in events]))
    check("non-member drop counted", ev_stats["dropped"]["not_pit_member"] == 1, str(ev_stats))
    check("event date = max quorum filing", events[0].event_date == D(2020, 1, 13),
          str(events[0]))


def test_missing_quarter_stops(tmp_path):
    d = str(tmp_path / "edgar_gap")
    _write_quarter_zip(d, "2020q1", [], [], [])
    raised = False
    try:
        collect_pbuys(d, "2020-01-01", "2020-06-30", universe_codes=["AAA"])
    except MissingQuarter as e:
        raised = "2020q2" in str(e)
    check("missing quarter raises with the gap named", raised,
          "a hole in the window must stop the run, not silently delete events")


# -- engine: entry price, hold, delisting --------------------------------------
class _Bars:
    """Synthetic provider. `series[ticker] = {iso: (open, close, adj_close)}`."""

    def __init__(self, series):
        self.series = series

    def get_bars_asof(self, ticker, end_date, lookback_days=60):
        s = self.series.get(ticker if isinstance(ticker, str) else str(ticker), {})
        end = str(end_date)[:10]
        keys = [k for k in sorted(s) if k <= end][-int(lookback_days):]
        out = []
        for k in keys:
            o, c, ac = s[k]
            out.append({"date": k, "open": o, "close": c, "adj_close": ac, "volume": 1_000_000.0})
        return out


def _flat_series(start, n, price, adj_mult=1.0, open_mult=1.0):
    d = date.fromisoformat(start)
    out = {}
    made = 0
    while made < n:
        if d.weekday() < 5:
            out[d.isoformat()] = (price * open_mult, price, price * adj_mult)
            made += 1
        d += timedelta(days=1)
    return out


def _cost():
    return ADVCostModel(half_spread_bps={1: 0.0, 2: 0.0, 3: 0.0}, impact_k_bps=0.0,
                        participation_cap=1.0)


def test_entry_is_next_trading_day_adjusted_open():
    """Entry must be the OPEN of the first trading day STRICTLY AFTER the event date, and the raw
    open must be put on the adjusted basis with that bar's own adj_close/close ratio."""
    # price 100, adj factor 2.0, open is 0.9x the close -> adjusted open = 90*2 = 180
    series = {"AAA": _flat_series("2020-01-01", 90, 100.0, adj_mult=2.0, open_mult=0.9)}
    ev = InsiderEvent(ticker="AAA", event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                      first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                      delisted_ever=False)
    bt = InsiderBacktester(_Bars(series), [ev], _cost(), {("AAA", "2020-01-08"): 1},
                           {("AAA", "2020-01-08"): 1e9}, hold_days=5, notional_pct=0.01,
                           capital=100_000.0, max_gross_exposure=1.0)
    r = bt.run("2020-01-01", "2020-03-01")
    check("one round trip", len(r.round_trips) == 1, str(r.summary["skipped"]))
    t = r.round_trips[0]
    check("entry is the next trading day", t["entry_date"] == "2020-01-09", t["entry_date"])
    check("entry price is the ADJUSTED open", abs(t["entry_price"] - 180.0) < 1e-9,
          f"got {t['entry_price']}, expected 90*2.0=180")
    check("exit price is the adjusted close", abs(t["exit_price"] - 200.0) < 1e-9,
          f"got {t['exit_price']}")
    check("hold honored", t["hold_days"] == 5, str(t["hold_days"]))


def test_missing_open_skips_event_not_fabricated():
    series = {"AAA": _flat_series("2020-01-01", 60, 100.0)}
    for k in list(series["AAA"]):
        if k == "2020-01-09":
            o, c, ac = series["AAA"][k]
            series["AAA"][k] = (None, c, ac)  # feed omits the open
    ev = InsiderEvent(ticker="AAA", event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                      first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                      delisted_ever=False)
    bt = InsiderBacktester(_Bars(series), [ev], _cost(), {("AAA", "2020-01-08"): 1},
                           {("AAA", "2020-01-08"): 1e9}, hold_days=5, notional_pct=0.01,
                           capital=100_000.0, max_gross_exposure=1.0)
    r = bt.run("2020-01-01", "2020-03-01")
    check("no open -> event skipped", len(r.round_trips) == 0)
    check("skip is counted", r.summary["skipped"]["no_entry_open_price"] == 1,
          str(r.summary["skipped"]))


def test_delisting_exits_at_last_available_close_and_is_flagged():
    """peadmc/peadbt behavior kept bit-for-bit: the position carries the LAST AVAILABLE close and
    exits at max_hold. We only add the diagnostic label so falling knives are visible."""
    series = {"AAA": _flat_series("2020-01-01", 12, 100.0)}  # bars stop after ~12 weekdays
    ev = InsiderEvent(ticker="AAA", event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                      first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                      delisted_ever=True)
    bt = InsiderBacktester(_Bars(series), [ev], _cost(), {("AAA", "2020-01-08"): 1},
                           {("AAA", "2020-01-08"): 1e9}, hold_days=20, notional_pct=0.01,
                           capital=100_000.0, max_gross_exposure=1.0)
    r = bt.run("2020-01-01", "2020-03-01")
    check("position still closes", len(r.round_trips) == 1, str(r.summary))
    t = r.round_trips[0]
    check("exit at last available close", abs(t["exit_price"] - 100.0) < 1e-9, str(t["exit_price"]))
    check("stale days recorded", t["stale_price_days"] >= STALE_EXIT_DAYS, str(t))
    check("exit reason flags the stall", t["exit_reason"] == "max_hold_stale_price",
          t["exit_reason"])
    check("summary counts it", r.summary["n_stale_price_exits"] == 1, str(r.summary))
    check("delisted flag carried onto the trip", t["delisted_ever"] is True, str(t))


def test_gross_cap_blocks_overleverage():
    """A $100k book with a 1.0x cap and 1% sizing must stop opening past the cap, as peadmc does."""
    series = {f"T{i}": _flat_series("2020-01-01", 90, 100.0) for i in range(150)}
    evs, tiers, advs = [], {}, {}
    for i in range(150):
        tk = f"T{i}"
        e = InsiderEvent(ticker=tk, event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                         first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                         delisted_ever=False)
        evs.append(e)
        tiers[(tk, "2020-01-08")] = 1
        advs[(tk, "2020-01-08")] = 1e9
    bt = InsiderBacktester(_Bars(series), evs, _cost(), tiers, advs, hold_days=30,
                           notional_pct=0.01, capital=100_000.0, max_gross_exposure=1.0)
    r = bt.run("2020-01-01", "2020-03-01")
    check("gross cap binds", r.summary["skipped"]["gross_cap_full"] > 0, str(r.summary["skipped"]))
    check("at most ~100 positions opened", r.summary["n_opened"] <= 100,
          str(r.summary["n_opened"]))


def test_no_adv_skips():
    series = {"AAA": _flat_series("2020-01-01", 60, 100.0)}
    ev = InsiderEvent(ticker="AAA", event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                      first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                      delisted_ever=False)
    bt = InsiderBacktester(_Bars(series), [ev], _cost(), {("AAA", "2020-01-08"): 1},
                           {("AAA", "2020-01-08"): None}, hold_days=5, notional_pct=0.01,
                           capital=100_000.0, max_gross_exposure=1.0)
    r = bt.run("2020-01-01", "2020-03-01")
    check("no ADV -> skipped, never guessed", r.summary["skipped"]["no_adv"] == 1,
          str(r.summary["skipped"]))


# -- CAR anchoring -------------------------------------------------------------
def test_car_rows_same_anchor_both_legs():
    """Stock and SPY are both anchored at the entry-day open; a flat market must give
    market_adj == raw stock return, with no phantom open-to-close market move."""
    stock = _flat_series("2020-01-01", 90, 100.0, open_mult=1.0)
    series = {"AAA": stock, "SPY": _flat_series("2020-01-01", 90, 50.0)}
    bars = _Bars(series)
    dates = sorted(stock)
    # stock doubles exactly on the hold-6 exit bar, so the expected raw return is +100%
    i0_ = dates.index("2020-01-09")
    stock[dates[i0_ + 6]] = (100.0, 200.0, 200.0)

    ev = InsiderEvent(ticker="AAA", event_date=D(2020, 1, 8), n_owners=2, n_buys=2,
                      first_trans_date=D(2020, 1, 2), last_trans_date=D(2020, 1, 6),
                      delisted_ever=False)

    def adj_open(tk, d):
        b = [x for x in bars.get_bars_asof(tk, d, 5) if x["date"] == str(d)[:10]]
        if not b:
            return None
        o, c, ac = b[-1]["open"], b[-1]["close"], b[-1]["adj_close"]
        return o * (ac / c)

    def adj_close(tk, d):
        b = bars.get_bars_asof(tk, d, 5)
        return b[-1]["adj_close"] if b else None

    i0 = dates.index("2020-01-09")
    rows = build_car_rows([ev], lambda e: i0, dates, adj_open, adj_close,
                          lambda d: adj_open("SPY", d), lambda d: adj_close("SPY", d), [6])
    check("one CAR row", len(rows) == 1, str(rows))
    r = rows[0]
    check("raw return computed", r["signed_raw"] is not None and abs(r["signed_raw"] - 1.0) < 1e-9,
          str(r["signed_raw"]))
    check("flat market -> madj == raw", abs(r["signed_madj"] - r["signed_raw"]) < 1e-12,
          f"madj {r['signed_madj']} vs raw {r['signed_raw']}")
    check("beta_adj None without history", r["signed_betaadj"] is None, str(r["signed_betaadj"]))


# -- aligned beta --------------------------------------------------------------
def test_aligned_beta_recovers_unit_beta():
    """A book whose daily returns ARE the market's must report aligned_beta ~= 1.0.

    Regression test for a real off-by-one: slicing the book and SPY return series to [:n] before
    handing them to trailing_beta (which aligns from the END) pairs each book return with the
    PREVIOUS day's market return. A hedged, near-zero-beta curve still looks fine under that bug,
    so only a curve with genuine market exposure exposes it.
    """
    from insiderbt.walkforward import InsiderWalkForward

    # deterministic, non-constant SPY path
    spy_px = [100.0]
    for i in range(80):
        spy_px.append(spy_px[-1] * (1.0 + (0.01 if i % 3 == 0 else -0.004)))
    d = date(2020, 1, 1)
    dates, closes = [], []
    while len(dates) < len(spy_px):
        if d.weekday() < 5:
            dates.append(d.isoformat())
            closes.append(spy_px[len(dates) - 1])
        d += timedelta(days=1)
    series = {"SPY": {dt: (c, c, c) for dt, c in zip(dates, closes)}}
    wf = InsiderWalkForward(_Bars(series), {}, {}, capital=100_000.0, notional_pct=0.01,
                            hold_days=60, max_gross_exposure=1.0, benchmark="SPY")
    # equity that reproduces the market's daily returns exactly
    equity = [100_000.0]
    for i in range(1, len(closes)):
        equity.append(equity[-1] * closes[i] / closes[i - 1])
    s = wf.summarize(dates, equity)
    check("unit-beta book reports beta ~1", abs(s["aligned_beta"] - 1.0) < 1e-6,
          f"got {s['aligned_beta']} -- an off-by-one in the SPY alignment shows up here")

    # a flat book must report beta 0, not None or a spurious value
    flat = [100_000.0] * len(dates)
    s0 = wf.summarize(dates, flat)
    check("flat book reports beta 0", abs(s0["aligned_beta"]) < 1e-12, str(s0["aligned_beta"]))

    # and a 0.5x-market book must report ~0.5
    half = [100_000.0]
    for i in range(1, len(closes)):
        half.append(half[-1] * (1.0 + 0.5 * (closes[i] / closes[i - 1] - 1.0)))
    sh = wf.summarize(dates, half)
    check("half-beta book reports beta ~0.5", abs(sh["aligned_beta"] - 0.5) < 1e-6,
          str(sh["aligned_beta"]))


if __name__ == "__main__":
    import tempfile
    from pathlib import Path

    test_cluster_detail_matches_preflight_counts()
    test_event_date_is_max_filing_of_first_two_owners()
    test_event_date_none_when_filing_missing()
    test_third_owner_does_not_extend_event_date()
    with tempfile.TemporaryDirectory() as td:
        test_collect_pbuys_and_pit_gate(Path(td))
    with tempfile.TemporaryDirectory() as td:
        test_missing_quarter_stops(Path(td))
    test_entry_is_next_trading_day_adjusted_open()
    test_missing_open_skips_event_not_fabricated()
    test_delisting_exits_at_last_available_close_and_is_flagged()
    test_gross_cap_blocks_overleverage()
    test_no_adv_skips()
    test_car_rows_same_anchor_both_legs()
    test_aligned_beta_recovers_unit_beta()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 50)
    print(f"RESULT: {passed}/{len(results)} insiderbt checks passed")
    sys.exit(0 if passed == len(results) else 1)
