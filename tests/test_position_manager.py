"""
test_position_manager.py — automatic exits, network-free with injected fakes.

Covers: pair reverts → both legs closed; pair still wide → held; PEAD past
horizon → closed; PEAD within horizon → held; data error → left open.
"""

import sys
from types import SimpleNamespace

from config.settings import reload_settings
from risk.position_manager import manage_exits

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _pos(symbol, qty, long=True):
    return SimpleNamespace(symbol=symbol, qty=str(qty), side="long" if long else "short")


class FakeBroker:
    def __init__(self, positions):
        self._positions = positions
        self.closed = []
        self.cancelled = 0

    def get_positions(self):
        return list(self._positions)

    def close_position(self, symbol):
        self.closed.append(symbol)

    def cancel_all_orders(self):
        self.cancelled += 1
        return 0


class FakeJournal:
    def __init__(self, trades):
        self._trades = trades
        self.recorded = []

    def all_trades(self):
        return list(self._trades)

    def record(self, order, fill, run_date=None, regime=None):
        self.recorded.append({**order, "run_date": run_date})
        return True


class FakeMD:
    """get_closes returns a per-ticker series; can raise to simulate a data error."""

    def __init__(self, series, raise_for=None):
        self._series = series
        self._raise_for = raise_for or set()

    def get_closes(self, ticker, lookback_days=60):
        if ticker in self._raise_for:
            raise RuntimeError("simulated data outage")
        return list(self._series[ticker])


def _ramp(n=252, base=100.0, step=0.01):
    return [base + step * i for i in range(n)]


SETTINGS = reload_settings()  # defaults: z_exit 0.5, max_hold 10, formation 252, min_obs 200
TODAY = "2026-06-30"


# ── Pairs ──────────────────────────────────────────────────────────────────────
def test_pair_reverts_closes_both_legs():
    # Identical legs → spread ≈ 0 → |z| ≤ z_exit → close both.
    md = FakeMD({"GS": _ramp(), "MS": _ramp()})
    broker = FakeBroker([_pos("GS", 100, long=True), _pos("MS", 80, long=False)])
    journal = FakeJournal(
        [
            {"ticker": "GS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
            {"ticker": "MS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
        ]
    )
    rep = manage_exits(broker, md, journal, settings=SETTINGS, today=TODAY)
    ok = (
        set(broker.closed) == {"GS", "MS"}
        and rep["closed_pairs"] == ["GS-MS"]
        and len(journal.recorded) == 2
        and broker.cancelled == 1
        and len(rep["alerts"]) == 2
    )
    check("pair_reverts_closes_both_legs", ok, f"closed={broker.closed} rep={rep['closed_pairs']}")


def test_pair_still_wide_held():
    wide = _ramp()
    wide[-1] += 25.0  # last point diverges → |z| large
    md = FakeMD({"GS": wide, "MS": _ramp()})
    broker = FakeBroker([_pos("GS", 100), _pos("MS", 80, long=False)])
    journal = FakeJournal(
        [
            {"ticker": "GS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
            {"ticker": "MS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
        ]
    )
    rep = manage_exits(broker, md, journal, settings=SETTINGS, today=TODAY)
    ok = broker.closed == [] and rep["closed_pairs"] == [] and broker.cancelled == 0
    check("pair_still_wide_held", ok, f"closed={broker.closed}")


def test_pair_data_error_left_open():
    md = FakeMD({"MS": _ramp()}, raise_for={"GS"})  # GS closes raise
    broker = FakeBroker([_pos("GS", 100), _pos("MS", 80, long=False)])
    journal = FakeJournal(
        [
            {"ticker": "GS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
            {"ticker": "MS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
        ]
    )
    rep = manage_exits(broker, md, journal, settings=SETTINGS, today=TODAY)
    ok = broker.closed == [] and rep["closed_pairs"] == []  # never close on uncertainty
    check("pair_data_error_left_open", ok, f"closed={broker.closed}")


def test_pair_insufficient_history_left_open():
    md = FakeMD({"GS": _ramp(50), "MS": _ramp(50)})  # only 50 < 200 min obs
    broker = FakeBroker([_pos("GS", 100), _pos("MS", 80, long=False)])
    journal = FakeJournal(
        [
            {"ticker": "GS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
            {"ticker": "MS", "strategy_tag": "pairs:GS-MS", "run_date": "2026-06-20"},
        ]
    )
    manage_exits(broker, md, journal, settings=SETTINGS, today=TODAY)
    check("pair_insufficient_history_left_open", broker.closed == [], f"closed={broker.closed}")


# ── PEAD ────────────────────────────────────────────────────────────────────────
def test_pead_past_horizon_closed():
    # opened 2026-06-10 → to 2026-06-30 is 14 weekdays ≥ 10 → close.
    broker = FakeBroker([_pos("NVDA", 50, long=True)])
    journal = FakeJournal([{"ticker": "NVDA", "strategy_tag": "pead", "run_date": "2026-06-10"}])
    rep = manage_exits(broker, FakeMD({}), journal, settings=SETTINGS, today=TODAY)
    ok = (
        broker.closed == ["NVDA"]
        and rep["closed_pead"] == ["NVDA"]
        and journal.recorded
        and journal.recorded[0]["side"] == "sell"
    )
    check("pead_past_horizon_closed", ok, f"closed={broker.closed} rec={journal.recorded}")


def test_pead_within_horizon_held():
    # opened 2026-06-26 → to 2026-06-30 is 2 weekdays < 10 → hold.
    broker = FakeBroker([_pos("NVDA", 50, long=True)])
    journal = FakeJournal([{"ticker": "NVDA", "strategy_tag": "pead", "run_date": "2026-06-26"}])
    rep = manage_exits(broker, FakeMD({}), journal, settings=SETTINGS, today=TODAY)
    ok = broker.closed == [] and rep["closed_pead"] == []
    check("pead_within_horizon_held", ok, f"closed={broker.closed}")


def test_unmapped_position_skipped():
    # A held name with no journal row is left alone (can't classify it).
    broker = FakeBroker([_pos("TSLA", 10, long=True)])
    journal = FakeJournal([])
    rep = manage_exits(broker, FakeMD({}), journal, settings=SETTINGS, today=TODAY)
    ok = broker.closed == [] and rep == {"closed_pairs": [], "closed_pead": [], "alerts": []}
    check("unmapped_position_skipped", ok, f"rep={rep}")


def test_no_positions_noop():
    broker = FakeBroker([])
    rep = manage_exits(broker, FakeMD({}), FakeJournal([]), settings=SETTINGS, today=TODAY)
    check("no_positions_noop", broker.closed == [] and broker.cancelled == 0, f"rep={rep}")


if __name__ == "__main__":
    test_pair_reverts_closes_both_legs()
    test_pair_still_wide_held()
    test_pair_data_error_left_open()
    test_pair_insufficient_history_left_open()
    test_pead_past_horizon_closed()
    test_pead_within_horizon_held()
    test_unmapped_position_skipped()
    test_no_positions_noop()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} position-manager checks passed")
    sys.exit(0 if passed == len(results) else 1)
