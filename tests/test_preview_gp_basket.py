"""test_preview_gp_basket.py -- pure GP-basket preview formatter (network-free)."""

import sys

from scripts.preview_gp_basket import format_basket_report

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _sig(t, side, size):
    return {
        "ticker": t,
        "side": side,
        "strategy": "gp",
        "size_usd": size,
        "weight": size / 100000.0,
    }


def test_report_has_legs_sectors_and_neutrality():
    signals = [
        _sig("HIQ", "long", 25000.0),  # Tech, GP 0.40
        _sig("MIDL", "long", 25000.0),  # Energy, GP 0.30
        _sig("LOQ", "short", 25000.0),  # Tech, GP 0.02
        _sig("MIDS", "short", 25000.0),  # Energy, GP 0.05
    ]
    gp = {"HIQ": 0.40, "MIDL": 0.30, "LOQ": 0.02, "MIDS": 0.05}
    sectors = {"HIQ": "Tech", "MIDL": "Energy", "LOQ": "Tech", "MIDS": "Energy"}
    rep = format_basket_report(
        signals, gp, sectors, 100000.0, universe_n=500, ranked_n=400, as_of="2026-06-30"
    )
    ok = "LONG leg" in rep and "SHORT leg" in rep and "DRY-RUN" in rep
    ok &= "HIQ" in rep and "LOQ" in rep
    # gross 100k, net 0 (dollar-neutral)
    ok &= "gross=$100,000" in rep and "net=$0" in rep
    # per-sector counts present (Tech 1 long / 1 short, Energy 1 / 1)
    ok &= "Tech" in rep and "Energy" in rep
    # long leg ordered by GP desc -> HIQ (0.40) before MIDL (0.30)
    ok &= rep.index("HIQ") < rep.index("MIDL")
    check("report_has_legs_sectors_and_neutrality", ok, "")


def test_net_signs_by_side_not_by_size_sign():
    # Robustness: even if size_usd arrives SIGNED (short = -2000, the old gp_live bug),
    # the report must sign by SIDE via abs() -> net stays ~0, not = gross.
    signals = [
        {"ticker": "L", "side": "long", "strategy": "gp", "size_usd": 2000.0, "weight": 0.02},
        {"ticker": "S", "side": "short", "strategy": "gp", "size_usd": -2000.0, "weight": 0.02},
    ]
    rep = format_basket_report(
        signals, {"L": 0.4, "S": 0.05}, {"L": "Tech", "S": "Tech"}, 100000.0, 10, 8, "x"
    )
    ok = "net=$0" in rep and "gross=$4,000" in rep  # net nets to 0, gross is the sum of |size|
    check("net_signs_by_side_not_by_size_sign", ok, "")


def test_report_handles_empty_and_missing_gp():
    # No signals -> renders header with zero counts, no crash.
    rep = format_basket_report([], {}, {}, 100000.0, universe_n=0, ranked_n=0, as_of=None)
    ok = "basket=0 (0 long / 0 short)" in rep and "net=$0" in rep
    # a name with no gp score renders 'n/a', never crashes
    rep2 = format_basket_report(
        [_sig("X", "long", 50000.0)], {}, {"X": None}, 100000.0, 1, 0, "2026-06-30"
    )
    ok &= "n/a" in rep2 and "Unknown" in rep2
    check("report_handles_empty_and_missing_gp", ok, "")


def test_report_reflects_shortable_exclusions():
    # The dry-run must surface which bottom-quintile names were dropped for
    # non-shortability, WITH a count, so the preview shows the book that will trade.
    signals = [_sig("HIQ", "long", 25000.0), _sig("LOQ", "short", 25000.0)]
    gp = {"HIQ": 0.40, "LOQ": 0.02}
    sectors = {"HIQ": "Tech", "LOQ": "Tech"}
    rep = format_basket_report(
        signals, gp, sectors, 100000.0, 500, 400, "2026-06-30", excluded=["LCID", "SPCE", "WOLF"]
    )
    ok = "3 non-shortable name(s) excluded" in rep
    ok &= "LCID" in rep and "SPCE" in rep and "WOLF" in rep
    ok &= "shortable only" in rep  # short-leg header reflects the filter
    check("report_reflects_shortable_exclusions", ok, "")


def test_report_excluded_none_vs_empty():
    signals = [_sig("HIQ", "long", 25000.0), _sig("LOQ", "short", 25000.0)]
    gp = {"HIQ": 0.40, "LOQ": 0.02}
    sectors = {"HIQ": "Tech", "LOQ": "Tech"}
    # excluded=None -> shortability NOT checked (no broker creds)
    rep_none = format_basket_report(signals, gp, sectors, 100000.0, 5, 4, "x", excluded=None)
    ok = "NOT checked" in rep_none
    # excluded=[] -> checked, none excluded
    rep_empty = format_basket_report(signals, gp, sectors, 100000.0, 5, 4, "x", excluded=[])
    ok &= "0 non-shortable name(s) excluded" in rep_empty and "(none)" in rep_empty
    # default (omitted) behaves like None -> backward-compatible with old callers
    rep_default = format_basket_report(signals, gp, sectors, 100000.0, 5, 4, "x")
    ok &= "NOT checked" in rep_default
    check("report_excluded_none_vs_empty", ok, "")


if __name__ == "__main__":
    test_report_has_legs_sectors_and_neutrality()
    test_net_signs_by_side_not_by_size_sign()
    test_report_handles_empty_and_missing_gp()
    test_report_reflects_shortable_exclusions()
    test_report_excluded_none_vs_empty()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} preview checks passed")
    sys.exit(0 if passed == len(results) else 1)
