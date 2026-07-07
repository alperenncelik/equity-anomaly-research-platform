"""
test_audit_ml_observations.py — offline audit of the ML training set (no network).

Covers: the pure bucket-by-reason summary over CLOSED rows; open rows ignored;
--write stamps excluded_reason for bad rows and NULL for clean ones WITHOUT
deleting any row; read-only default writes nothing.
"""

import os
import sys
import tempfile

from analytics.trade_journal import TradeJournal
from ml.dataset import SanityPolicy
from scripts.audit_ml_observations import audit_observations, main

results: list[tuple[str, bool]] = []

_POLICY = SanityPolicy(1.0, 10.0, frozenset(), frozenset())


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _journal_path() -> str:
    return os.path.join(tempfile.mkdtemp(), "audit.db")


def _open_pead(j, ticker, side="long", run_date="2026-01-01"):
    j.record_observation(
        {
            "run_date": run_date,
            "opened_at": f"{run_date}T15:30:00+00:00",
            "strategy": "pead",
            "ticker": ticker,
            "pair_id": None,
            "side": side,
            "size_usd": 1000.0,
            "regime": "neutral",
            "features": {"side": side},
        }
    )
    return j.export_observations()[-1]["obs_id"]


def _close(j, obs_id, entry_price, ret, label="loss"):
    j._close_observation(
        obs_id,
        entry_price=entry_price,
        exit_price=entry_price,
        realized_pnl=-1.0 if label == "loss" else 1.0,
        realized_return_pct=ret,
        holding_days=1,
        label=label,
        exit_reason=None,
        closed_at="2026-01-05T21:00:00+00:00",
    )


def _make_db() -> tuple[str, str, str, str]:
    path = _journal_path()
    j = TradeJournal(db_path=path)
    clean = _open_pead(j, "AAA", run_date="2026-01-01")
    bad = _open_pead(j, "BB", run_date="2026-01-02")
    still_open = _open_pead(j, "CCC", run_date="2026-01-03")  # left open → ignored
    _close(j, clean, entry_price=10.0, ret=-0.05)  # legit loss → trainable
    _close(j, bad, entry_price=0.02, ret=-0.9)  # sub-$1 halted signature → excluded
    return path, clean, bad, still_open


def test_audit_buckets_by_reason_and_ignores_open():
    path, clean, bad, _open = _make_db()
    j = TradeJournal(db_path=path)
    rep = audit_observations(j.export_observations(), _POLICY)
    pead = rep["per_strategy"]["pead"]
    ok = (
        pead["closed"] == 2  # the still-open row is not counted
        and pead["trainable"] == 1
        and pead["excluded"] == 1
        and pead["by_reason"] == {"subfloor_entry_price": 1}
        and pead["excluded_ids"] == [bad]
        and rep["totals"]["excluded"] == 1
    )
    check("audit_buckets_by_reason_and_ignores_open", ok, f"pead={pead}")


def test_write_stamps_reason_and_deletes_nothing():
    path, clean, bad, _open = _make_db()
    rc = main(["--db", path, "--write"])
    j = TradeJournal(db_path=path)
    by_id = {o["obs_id"]: o for o in j.export_observations()}
    ok = (
        rc == 0
        and by_id[bad]["excluded_reason"] == "subfloor_entry_price"
        and by_id[clean]["excluded_reason"] is None
        and len(by_id) == 3  # all rows still present — nothing deleted
    )
    check("write_stamps_reason_and_deletes_nothing", ok, f"rows={len(by_id)}")


def test_readonly_default_writes_nothing():
    path, clean, bad, _open = _make_db()
    rc = main(["--db", path])  # no --write
    j = TradeJournal(db_path=path)
    reasons = [o.get("excluded_reason") for o in j.export_observations()]
    ok = rc == 0 and all(r is None for r in reasons)
    check("readonly_default_writes_nothing", ok, f"reasons={reasons}")


if __name__ == "__main__":
    test_audit_buckets_by_reason_and_ignores_open()
    test_write_stamps_reason_and_deletes_nothing()
    test_readonly_default_writes_nothing()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} audit checks passed")
    sys.exit(0 if passed == len(results) else 1)
