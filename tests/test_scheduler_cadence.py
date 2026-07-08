"""test_scheduler_cadence.py -- GP monthly / pead-pairs daily cadence (network-free).

The 06:00 run_kind decision routes the graph and keeps the GP monthly book and the
pead/pairs daily book from ever trading on the same run.
"""

import sys
from datetime import date

from scheduler import _is_first_trading_day_of_month, todays_run_kind

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def test_first_trading_day_of_month():
    ok = _is_first_trading_day_of_month(date(2026, 7, 1))  # Wed -> first weekday
    ok &= not _is_first_trading_day_of_month(date(2026, 8, 1))  # Sat
    ok &= not _is_first_trading_day_of_month(date(2026, 8, 2))  # Sun
    ok &= _is_first_trading_day_of_month(date(2026, 8, 3))  # Mon -> first weekday
    ok &= not _is_first_trading_day_of_month(date(2026, 8, 4))  # Tue (2nd weekday)
    ok &= not _is_first_trading_day_of_month(date(2026, 7, 15))  # mid-month
    check("first_trading_day_of_month", ok, "")


def test_run_kind_gp_is_monthly():
    # gp-only: rebalance on the first trading day, idle otherwise.
    ok = todays_run_kind(["gp"], date(2026, 8, 3)) == "gp_rebalance"
    ok &= todays_run_kind(["gp"], date(2026, 8, 4)) is None  # idle (not rebalance day)
    ok &= todays_run_kind(["gp"], date(2026, 8, 17)) is None
    check("run_kind_gp_is_monthly", ok, "")


def test_run_kind_pead_pairs_daily_and_restore():
    ok = todays_run_kind(["pead", "pairs"], date(2026, 8, 4)) == "daily"
    ok &= todays_run_kind(["pead", "pairs"], date(2026, 8, 3)) == "daily"  # gp not selected
    ok &= todays_run_kind(["pairs"], date(2026, 8, 17)) == "daily"
    ok &= todays_run_kind([], date(2026, 8, 3)) is None  # nothing selected -> idle
    check("run_kind_pead_pairs_daily_and_restore", ok, "")


def test_run_kind_mixed_gp_takes_rebalance_day():
    # A mixed set (not the intended use) rebalances GP on the first trading day and
    # runs the daily book otherwise -- the two never collide on one run.
    ok = todays_run_kind(["gp", "pead"], date(2026, 8, 3)) == "gp_rebalance"
    ok &= todays_run_kind(["gp", "pead"], date(2026, 8, 4)) == "daily"
    check("run_kind_mixed_gp_takes_rebalance_day", ok, "")


if __name__ == "__main__":
    test_first_trading_day_of_month()
    test_run_kind_gp_is_monthly()
    test_run_kind_pead_pairs_daily_and_restore()
    test_run_kind_mixed_gp_takes_rebalance_day()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} scheduler-cadence checks passed")
    sys.exit(0 if passed == len(results) else 1)
