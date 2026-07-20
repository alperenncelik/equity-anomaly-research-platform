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
         "ref_open": 100.0, "ref_prior_close": 100.0, "ref_decision": 101.0},
    ]
    rep = build_fill_slippage_report(fills)
    row = rep["per_fill"][0]
    ok = abs(row["slippage_bps_vs_open"] - 200.0) < 1e-6  # +2% vs open
    ok &= abs(row["slippage_bps_vs_prior_close"] - 200.0) < 1e-6  # +2% vs prior close (incl. any gap)
    ok &= abs(row["slippage_bps_vs_decision"] - (102.0 / 101.0 - 1.0) * 1e4) < 1e-6  # vs decision price
    ok &= abs(rep["round_trip_bps_vs_open"] - 2.0 * 200.0) < 1e-6  # entry + exit = 2x one-way
    ok &= rep["headline"]["verdict_microlite_model_vs_measured"] == "OPTIMISTIC"  # 200 bps >> 15.2 model
    ok &= rep["headline"]["measured_is_lower_bound"] is True
    check("prior_close_and_decision_and_roundtrip", ok, f"rt={rep['round_trip_bps_vs_open']}")


def test_verdict_bands_and_side_split():
    # measured one-way below 0.75*model -> CONSERVATIVE; buy/sell buckets split correctly.
    fills = [
        {"symbol": "AAA", "side": "buy", "qty": 100, "price": 100.05, "notional": 10_005.0, "ref_open": 100.0},  # +5 bps
        {"symbol": "BBB", "side": "sell_short", "qty": 100, "price": 99.95, "notional": 9_995.0, "ref_open": 100.0},  # +5 bps cost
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


def _run_all():
    test_signed_bps_convention()
    test_notional_weighting()
    test_missing_reference_reported_not_fabricated()
    test_prior_close_and_decision_and_roundtrip()
    test_verdict_bands_and_side_split()
    test_json_safe_and_caveat_present()


if __name__ == "__main__":
    _run_all()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
