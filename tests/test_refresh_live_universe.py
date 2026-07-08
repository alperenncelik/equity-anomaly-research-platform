"""test_refresh_live_universe.py -- committed universe builder embeds sectors (offline)."""

import json
import os
import sys
import tempfile

from scripts.refresh_live_universe import build

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _snapshot_dir(members):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "2026Q2.json"), "w") as f:
        json.dump({"quarter_end": "2026-06-30", "members": members}, f)
    return d


def test_build_embeds_sectors_from_snapshot():
    members = [
        {"code": "AAA", "tier": 1, "sector": "Information Technology"},
        {"code": "BBB", "tier": 2, "sector": "Energy"},
        {"code": "CCC", "tier": 3, "sector": "Financials"},  # tier 3 -> excluded
    ]
    payload = build(_snapshot_dir(members), tiers=[1, 2])
    ok = payload["tickers"] == ["AAA", "BBB"]  # tier1+2 only, sorted
    ok &= payload["sectors"] == {"AAA": "Information Technology", "BBB": "Energy"}
    ok &= "CCC" not in payload["sectors"]  # excluded tier not seeded
    ok &= payload["n"] == 2 and payload["as_of"] == "2026-06-30"
    check("build_embeds_sectors_from_snapshot", ok, f"sectors={payload['sectors']}")


def test_build_tolerates_snapshot_without_sectors():
    # A snapshot whose members carry NO sector -> sectors {} (runtime resolves later),
    # and a member missing a sector is simply absent (never fabricated).
    members = [
        {"code": "AAA", "tier": 1},  # no sector
        {"code": "BBB", "tier": 1, "gics_sector": "Utilities"},  # alternate key honored
    ]
    payload = build(_snapshot_dir(members), tiers=[1, 2])
    ok = payload["tickers"] == ["AAA", "BBB"]
    ok &= payload["sectors"] == {"BBB": "Utilities"}  # AAA absent, not guessed
    check("build_tolerates_snapshot_without_sectors", ok, f"sectors={payload['sectors']}")


if __name__ == "__main__":
    test_build_embeds_sectors_from_snapshot()
    test_build_tolerates_snapshot_without_sectors()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} refresh-universe checks passed")
    sys.exit(0 if passed == len(results) else 1)
