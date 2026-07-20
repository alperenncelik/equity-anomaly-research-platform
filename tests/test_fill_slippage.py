"""test_fill_slippage.py -- EXPLORATORY realized execution-cost measurement (network-free).

Synthetic fills with known prices. Covers: the signed slippage-in-bps convention (POSITIVE = cost)
for buys and sells including sell_short; notional weighting; missing reference prices reported
unavailable (never fabricated); the round-trip / headline verdict; and JSON-safety of the payload.
"""

import json
import sys

from diag.fillcost import (
    build_fill_slippage_report,
    compute_fill_rows,
    normalize_side,
    slippage_bps,
)
from diag.refprice import ReferenceResolver, eodhd_symbol, select_references

sys.path.insert(0, ".")

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def test_signed_bps_convention():
    # BUY above reference = cost (+); BUY below = gain (-). SELL below reference = cost (+); above = gain (-).
    ok = abs(slippage_bps(101.0, 100.0, "buy") - 100.0) < 1e-9  # paid 1% more -> +100 bps
    ok &= abs(slippage_bps(99.0, 100.0, "buy") + 100.0) < 1e-9  # paid 1% less -> -100 bps
    ok &= abs(slippage_bps(99.0, 100.0, "sell") - 100.0) < 1e-9  # received 1% less -> +100 bps
    ok &= abs(slippage_bps(101.0, 100.0, "sell") + 100.0) < 1e-9  # received 1% more -> -100 bps
    ok &= normalize_side("sell_short") == "sell"  # short sales collapse to sell
    ok &= abs(slippage_bps(99.0, 100.0, "sell_short") - 100.0) < 1e-9
    ok &= slippage_bps(100.0, None, "buy") is None  # missing reference -> None
    ok &= slippage_bps(100.0, 0.0, "buy") is None  # non-positive reference -> None
    check("signed_bps_convention", ok, "")


def test_notional_weighting():
    # A big-notional fill at +10 bps and a small-notional fill at +50 bps: notional-weighted must
    # pull toward the big fill (near 10), not the simple mean (30).
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 1000, "price": 100.10, "notional": 100_100.0, "ref_open": 100.0},
        {"symbol": "BBB", "side": "buy", "qty": 10, "price": 100.50, "notional": 1_005.0, "ref_open": 100.0},
    ]
    rep = build_fill_slippage_report(fills)
    st = rep["summary"]["all"]["vs_open"]
    nw, mean = st["notional_weighted"], st["mean"]
    ok = abs(mean - 30.0) < 1.0  # simple mean ~ (10+50)/2 = 30
    ok &= nw < 15.0 and nw > 9.0  # notional-weighted pulled to the big fill (~10)
    ok &= st["count"] == 2 and st["n_missing_reference"] == 0
    check("notional_weighting", ok, f"mean={mean:.1f} nw={nw:.2f}")


def test_missing_reference_reported_not_fabricated():
    # One fill has no open reference -> its vs_open slippage is None and counted as missing, never
    # invented; the decision reference (absent on all) is fully unavailable.
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 10, "price": 101.0, "notional": 1010.0, "ref_open": 100.0},
        {"symbol": "BBB", "side": "sell", "qty": 10, "price": 99.0, "notional": 990.0, "ref_open": None},
    ]
    rows = compute_fill_rows(fills)
    rep = build_fill_slippage_report(fills)
    st_open = rep["summary"]["all"]["vs_open"]
    st_dec = rep["summary"]["all"]["vs_decision"]
    ok = rows[1]["slippage_bps_vs_open"] is None  # not fabricated
    ok &= st_open["count"] == 1 and st_open["n_missing_reference"] == 1
    ok &= st_dec["count"] == 0 and st_dec["notional_weighted"] is None  # decision unavailable
    check("missing_reference_reported_not_fabricated", ok, f"open_missing={st_open['n_missing_reference']}")


def test_prior_close_and_decision_and_roundtrip():
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 100, "price": 102.0, "notional": 10_200.0,
         "transaction_time": "2026-07-09T13:30:03Z",  # 09:30 ET open -> valid execution proxy
         "ref_open": 100.0, "ref_prior_close": 100.0, "ref_decision": 101.0},
    ]
    rep = build_fill_slippage_report(fills)
    row = rep["per_fill"][0]
    ok = abs(row["slippage_bps_vs_open"] - 200.0) < 1e-6  # +2% vs open
    ok &= abs(row["slippage_bps_vs_prior_close"] - 200.0) < 1e-6  # +2% vs prior close (incl. any gap)
    ok &= abs(row["slippage_bps_vs_decision"] - (102.0 / 101.0 - 1.0) * 1e4) < 1e-6  # vs decision price
    ok &= abs(rep["round_trip_bps_vs_open"] - 2.0 * 200.0) < 1e-6  # entry + exit = 2x at-open one-way
    ok &= rep["headline"]["verdict_microlite_model_vs_measured"] == "OPTIMISTIC"  # 200 bps >> 15.2 model
    ok &= rep["headline"]["measured_is_lower_bound"] is True
    ok &= rep["headline"]["n_fills_at_market_open"] == 1
    check("prior_close_and_decision_and_roundtrip", ok, f"rt={rep['round_trip_bps_vs_open']}")


def test_verdict_bands_and_side_split():
    # measured one-way below 0.75*model -> CONSERVATIVE; buy/sell buckets split correctly.
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 100, "price": 100.05, "notional": 10_005.0,
         "transaction_time": "2026-07-09T13:30:03Z", "ref_open": 100.0},  # +5 bps, at open
        {"symbol": "BBB", "side": "sell_short", "qty": 100, "price": 99.95, "notional": 9_995.0,
         "transaction_time": "2026-07-09T13:30:04Z", "ref_open": 100.0},  # +5 bps cost, at open
    ]
    rep = build_fill_slippage_report(fills)
    ok = rep["headline"]["verdict_microlite_model_vs_measured"] == "CONSERVATIVE"  # ~5 bps < 0.75*15.2
    ok &= rep["summary"]["buy"]["vs_open"]["count"] == 1
    ok &= rep["summary"]["sell"]["vs_open"]["count"] == 1  # sell_short bucketed as sell
    ok &= rep["summary"]["sell"]["vs_open"]["median"] > 0.0  # sell below open is a cost
    check("verdict_bands_and_side_split", ok, f"verdict={rep['headline']['verdict_microlite_model_vs_measured']}")


def test_json_safe_and_caveat_present():
    fills = [{"symbol": "AAA", "side": "buy", "qty": 100, "price": 100.2, "notional": 10_020.0, "ref_open": 100.0}]
    rep = build_fill_slippage_report(fills, source="test", window={"since": "2026-07-08"}, reproduce="cmd", git_commit="abc")
    s = json.dumps(rep)  # must be JSON-safe (native floats / None)
    ok = rep["exploratory"] is True and rep["registered"] is False
    ok &= "LOWER BOUND" in rep["caveat"] and "LOWER BOUND" in rep["conclusion"]
    ok &= "SIMULATED" in rep["caveat"]  # mandatory paper-fill caveat
    ok &= "GO" not in rep["conclusion"].upper().split() and "DSR" not in s and "PASS" not in s.upper()
    ok &= rep["n_fills"] == 1
    check("json_safe_and_caveat_present", ok, f"len={len(s)}")


def _bars(*pairs):
    # pairs: (date, open, close)
    return [{"date": d, "open": o, "close": c} for d, o, c in pairs]


def test_reference_resolves_by_fill_date_outside_any_window():
    # REGRESSION (hypothesis a): a July-2026 fill date must resolve even though earlier study code
    # used a 2026-06-30 window. The resolver is driven by the FILL DATE and queries a range that
    # BRACKETS it; select_references picks that date's OPEN + the prior day's CLOSE.
    bars = _bars(("2026-07-07", 100.0, 101.0), ("2026-07-08", 101.5, 102.0), ("2026-07-09", 102.5, 103.0))
    ref_open, prior_close, reason = select_references(bars, "2026-07-09")
    ok = ref_open == 102.5 and prior_close == 102.0 and reason == "ok"

    seen = {}

    def fake_fetch(url):
        seen["url"] = url
        return 200, "[]", bars  # non-empty list -> success

    r = ReferenceResolver(api_key="X", cache_dir=None, fetch=fake_fetch)
    out = r.resolve("APPF", "2026-07-09")  # a date far outside any 2026-06-30 study window
    ok &= out["ref_open"] == 102.5 and out["ref_prior_close"] == 102.0 and out["reference_reason"] == "ok"
    ok &= out["reference_request"]["from"] <= "2026-07-09" <= out["reference_request"]["to"]  # range brackets the fill date
    check("reference_resolves_by_fill_date_outside_any_window", ok, f"req={out['reference_request']}")


def test_symbol_format_and_missing_reason_surfaced():
    # (hypothesis b) bare 'APPF' -> 'APPF.US', class share 'BRK.B' -> 'BRK-B.US', '*.US' passthrough.
    ok = eodhd_symbol("APPF") == "APPF.US" and eodhd_symbol("BRK.B") == "BRK-B.US" and eodhd_symbol("SPY.US") == "SPY.US"

    captured = {}

    def fetch_404(url):
        captured["url"] = url
        return 404, "Ticker Not Found.", {"error": "not found"}

    r = ReferenceResolver(api_key="X", cache_dir=None, fetch=fetch_404)
    out = r.resolve("APPF", "2026-07-09")
    ok &= out["ref_open"] is None and out["ref_prior_close"] is None  # never fabricated
    ok &= out["reference_reason"] == "symbol_not_found_http_404"  # reason surfaced, not silent None
    ok &= "APPF.US" in captured["url"] and out["reference_request"]["symbol_queried"] == "APPF.US"

    # a transport error (no HTTP status) is surfaced too, not swallowed
    r2 = ReferenceResolver(api_key="X", cache_dir=None, fetch=lambda u: (None, "timeout", None))
    out2 = r2.resolve("PJT", "2026-07-09")
    ok &= out2["reference_reason"] == "transport_error" and out2["ref_open"] is None

    # empty 200 response -> 'empty_response', still not fabricated
    r3 = ReferenceResolver(api_key="X", cache_dir=None, fetch=lambda u: (200, "[]", []))
    out3 = r3.resolve("PJT", "2026-07-09")
    ok &= out3["reference_reason"] == "empty_response" and out3["ref_open"] is None
    check("symbol_format_and_missing_reason_surfaced", ok, "")


def test_fill_timing_splits_execution_from_intraday_drift():
    from diag.fillcost import at_market_open

    # 09:30 ET open == 13:30 UTC (EDT); a 15:00 UTC fill (11:00 ET) is well after the open.
    ok = at_market_open("2026-07-09T13:30:03Z") is True
    ok &= at_market_open("2026-07-09T14:36:00Z") is False  # 10:36 ET -> intraday
    ok &= at_market_open(None) is False
    # a big vs-open number from a LATER fill must NOT drive the execution verdict -- only the at-open
    # fill counts toward the clean execution figure.
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 100, "price": 100.06, "notional": 10_006.0,
         "transaction_time": "2026-07-09T13:30:02Z", "ref_open": 100.0},  # +6 bps at the open
        {"symbol": "MARA", "side": "buy", "qty": 100, "price": 110.0, "notional": 11_000.0,
         "transaction_time": "2026-07-09T14:36:00Z", "ref_open": 100.0},  # +1000 bps but INTRADAY drift
    ]
    rep = build_fill_slippage_report(fills)
    ft = rep["fill_timing"]
    ok &= ft["n_at_market_open"] == 1 and ft["n_after_open"] == 1
    clean = rep["execution_slippage_at_market_open"]["vs_open"]
    ok &= clean["count"] == 1 and abs(clean["notional_weighted"] - 6.0) < 1e-6  # only the at-open fill
    ok &= abs(rep["headline"]["measured_one_way_bps_vs_open_at_market_open_notional_weighted"] - 6.0) < 1e-6
    ok &= rep["headline"]["full_sample_one_way_bps_vs_open_notional_weighted"] > 400.0  # contaminated, reported separately
    ok &= rep["headline"]["verdict_microlite_model_vs_measured"] == "CONSERVATIVE"  # 6 bps < 0.75*15.2, NOT driven by the 1000 bps drift
    ok &= "INTRADAY drift" in rep["conclusion"] and "at-open" in rep["conclusion"].lower()
    check("fill_timing_splits_execution_from_intraday_drift", ok, f"clean={clean['notional_weighted']:.1f} full={rep['headline']['full_sample_one_way_bps_vs_open_notional_weighted']:.0f}")


def test_report_surfaces_reference_availability():
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 10, "price": 101.0, "notional": 1010.0, "fill_date": "2026-07-09",
         "ref_open": 100.0, "reference_reason": "ok", "reference_request": {"symbol_queried": "AAA.US"}},
        {"symbol": "BBB", "side": "sell", "qty": 10, "price": 99.0, "notional": 990.0, "fill_date": "2026-07-09",
         "ref_open": None, "reference_reason": "symbol_not_found_http_404", "reference_request": {"symbol_queried": "BBB.US"}},
    ]
    rep = build_fill_slippage_report(fills)
    ra = rep["reference_availability"]
    ok = ra["n_with_open"] == 1 and ra["n_missing_open"] == 1
    ok &= ra["by_reason"] == {"ok": 1, "symbol_not_found_http_404": 1}  # reasons counted, never silent
    ok &= len(ra["examples"]) == 2 and ra["examples"][1]["reference_reason"] == "symbol_not_found_http_404"
    ok &= rep["per_fill"][1]["reference_reason"] == "symbol_not_found_http_404"
    check("report_surfaces_reference_availability", ok, f"by_reason={ra['by_reason']}")


def _run_all():
    test_signed_bps_convention()
    test_notional_weighting()
    test_missing_reference_reported_not_fabricated()
    test_prior_close_and_decision_and_roundtrip()
    test_verdict_bands_and_side_split()
    test_reference_resolves_by_fill_date_outside_any_window()
    test_symbol_format_and_missing_reason_surfaced()
    test_fill_timing_splits_execution_from_intraday_drift()
    test_report_surfaces_reference_availability()
    test_json_safe_and_caveat_present()


if __name__ == "__main__":
    _run_all()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
