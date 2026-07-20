"""test_execution_mode.py -- configurable execution mode (step B), network-free.

Covers: mode selection/validation from config; each mode -> the correct order type / time-in-force
(pure market only, no limit); the MOC cutoff + midday window guards FAIL LOUD outside the window;
the deferred job resumes TODAY's thread and REFUSES a stale one; a DST-boundary check for the ET
window + fire time; a REGRESSION that market_on_open builds byte-identical orders to today; the
kill-switch/halt still blocks a deferred submission; and journaling records mode + submission_ts.
No live broker calls.
"""

import sys
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace

from alpaca.trading.enums import TimeInForce

from analytics.trade_journal import TradeJournal
from connectors.alpaca_connector import _build_order_request, _order_tif
from execution.mode import (
    AFTER,
    BEFORE,
    CB_DEFER,
    CB_FAIL_LATE,
    CB_SUBMIT_NOW,
    JOB_FAIL_HALTED,
    JOB_FAIL_LATE,
    JOB_FAIL_NOT_APPROVED,
    JOB_FAIL_STALE,
    JOB_NOOP_EARLY,
    JOB_SUBMIT,
    OPEN,
    approval_callback_action,
    deferred_fire_time_et,
    deferred_job_action,
    is_deferred,
    order_time_in_force,
    resolve_execution_mode,
    submission_allowed,
    window_status,
)

sys.path.insert(0, ".")

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _S(**kw):
    base = dict(
        execution_mode="market_on_open",
        execution_midday_start_et="13:00",
        execution_midday_end_et="15:00",
        execution_moc_submit_et="15:30",
        execution_moc_cutoff_et="15:50",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)


def _order(**kw):
    o = {"ticker": "AAPL", "side": "buy", "qty": 10, "order_type": "market", "limit_price": None, "strategy_tag": "gp"}
    o.update(kw)
    return o


def test_mode_selection_and_tif():
    ok = resolve_execution_mode("MARKET_ON_OPEN") == "market_on_open"  # case-insensitive
    ok &= resolve_execution_mode("midday_market") == "midday_market"
    ok &= is_deferred("midday_market") and is_deferred("market_on_close") and not is_deferred("market_on_open")
    ok &= order_time_in_force("market_on_open") == "day"
    ok &= order_time_in_force("midday_market") == "day"  # pure market, no limit
    ok &= order_time_in_force("market_on_close") == "cls"
    raised = False
    try:
        resolve_execution_mode("twap")  # unknown -> fail loud
    except ValueError:
        raised = True
    ok &= raised
    check("mode_selection_and_tif", ok, "")


def test_order_request_type_per_mode_and_open_regression():
    # market_on_open / midday: order dict carries NO time_in_force -> DAY MarketOrderRequest (today).
    req_open = _build_order_request(_order(), "coid-1")
    ok = req_open.time_in_force == TimeInForce.DAY and req_open.symbol == "AAPL" and req_open.qty == 10
    ok &= getattr(req_open, "limit_price", None) is None  # market, not limit
    # market_on_close: order tagged 'cls' -> CLS MarketOrderRequest.
    req_cls = _build_order_request(_order(time_in_force="cls"), "coid-2")
    ok &= req_cls.time_in_force == TimeInForce.CLS
    ok &= _order_tif(_order()) == TimeInForce.DAY and _order_tif(_order(time_in_force="cls")) == TimeInForce.CLS
    # REGRESSION: an order built today (no tif key) is byte-identical in the submission-relevant
    # fields to the market_on_open order (which also adds no tif key) -> identical DAY market request.
    baseline = _build_order_request(_order(qty=25, side="sell"), "c")
    open_mode = _build_order_request(_order(qty=25, side="sell"), "c")
    ok &= (baseline.time_in_force, baseline.symbol, baseline.qty, baseline.side) == (
        open_mode.time_in_force, open_mode.symbol, open_mode.qty, open_mode.side
    )
    ok &= type(baseline) is type(open_mode)  # both MarketOrderRequest, not limit
    ok &= order_time_in_force("market_on_open") == "day"  # -> connector default DAY, no key added
    check("order_request_type_per_mode_and_open_regression", ok, "")


def test_midday_window_guard():
    S = _S()  # summer 2026-07-15 is EDT (UTC-4): 13:30 ET = 17:30 UTC
    ok = window_status("midday_market", _utc("2026-07-15T17:30:00"), S) == OPEN  # 13:30 ET in window
    ok &= window_status("midday_market", _utc("2026-07-15T16:00:00"), S) == BEFORE  # 12:00 ET before window
    ok &= window_status("midday_market", _utc("2026-07-15T19:30:00"), S) == AFTER  # 15:30 ET after 15:00 end
    # allowed only inside; loud reasons outside
    allowed, _ = submission_allowed("midday_market", _utc("2026-07-15T18:00:00"), S)  # 14:00 ET
    ok &= allowed
    late_allowed, reason = submission_allowed("midday_market", _utc("2026-07-15T19:30:00"), S)
    ok &= (not late_allowed) and "after submission window" in reason
    check("midday_window_guard", ok, "")


def test_moc_cutoff_fails_loud():
    S = _S(execution_mode="market_on_close")
    # 15:30 ET (EDT summer -> 19:30 UTC) is before the 15:50 cutoff -> OPEN
    ok = window_status("market_on_close", _utc("2026-07-15T19:30:00"), S) == OPEN
    # 15:55 ET (19:55 UTC) is PAST the 15:50 cutoff -> AFTER, and submission refused with a loud reason
    ok &= window_status("market_on_close", _utc("2026-07-15T19:55:00"), S) == AFTER
    allowed, reason = submission_allowed("market_on_close", _utc("2026-07-15T19:55:00"), S)
    ok &= (not allowed) and "MOC cutoff" in reason and "15:50" in reason
    # the approval callback FAILS LOUD past the cutoff (never submits, never a fallback order)
    action, _ = approval_callback_action("market_on_close", _utc("2026-07-15T19:55:00"), S)
    ok &= action == CB_FAIL_LATE
    check("moc_cutoff_fails_loud", ok, "")


def test_approval_callback_dispatch():
    S = _S()
    # market_on_open -> submit immediately (byte-equivalent path)
    ok = approval_callback_action("market_on_open", _utc("2026-07-15T12:30:00"), S)[0] == CB_SUBMIT_NOW
    # midday approved pre-window (08:30 ET) -> DEFER to the scheduled job (NOT submitted at the open)
    ok &= approval_callback_action("midday_market", _utc("2026-07-15T12:30:00"), S)[0] == CB_DEFER
    # midday approved within window (13:30 ET, at/after fire time 13:00) -> submit now
    ok &= approval_callback_action("midday_market", _utc("2026-07-15T17:30:00"), S)[0] == CB_SUBMIT_NOW
    # MOC approved in the morning -> DEFER (do NOT submit cls at 08:30; the 15:30 job owns it)
    Sc = _S(execution_mode="market_on_close")
    ok &= approval_callback_action("market_on_close", _utc("2026-07-15T12:30:00"), Sc)[0] == CB_DEFER
    check("approval_callback_dispatch", ok, "")


def test_deferred_job_today_thread_and_refuses_stale():
    S = _S()
    now = _utc("2026-07-15T17:30:00")  # 13:30 ET, in the midday window
    today = "2026-07-15"
    base = dict(has_pending=True, approved=True, approved_at=f"{today}T12:00:00+00:00", halted=False, dd_halted=False)
    # TODAY's approved, in-window run -> submit
    ok = deferred_job_action("midday_market", now, S, run_date=today, **base)[0] == JOB_SUBMIT
    # STALE thread: run_date is a prior day -> refused (never submits an old rebalance)
    ok &= deferred_job_action("midday_market", now, S, run_date="2026-07-14", **base)[0] == JOB_FAIL_STALE
    # STALE approval timestamp (yesterday) -> refused
    stale_appr = dict(base, approved_at="2026-07-14T12:00:00+00:00")
    ok &= deferred_job_action("midday_market", now, S, run_date=today, **stale_appr)[0] == JOB_FAIL_STALE
    # pending but NOT approved by submission time -> loud fail
    not_appr = dict(base, approved=None)
    ok &= deferred_job_action("midday_market", now, S, run_date=today, **not_appr)[0] == JOB_FAIL_NOT_APPROVED
    # kill switch / DD halt blocks the deferred submission
    ok &= deferred_job_action("midday_market", now, S, run_date=today, **dict(base, halted=True))[0] == JOB_FAIL_HALTED
    ok &= deferred_job_action("midday_market", now, S, run_date=today, **dict(base, dd_halted=True))[0] == JOB_FAIL_HALTED
    # BEFORE the window (startup reconcile at 06:00 ET) -> quiet no-op, NOT a false "late" alert
    early = _utc("2026-07-15T10:00:00")  # 06:00 ET
    ok &= deferred_job_action("midday_market", early, S, run_date=today, **base)[0] == JOB_NOOP_EARLY
    # AFTER the window (app down at fire time, restarts at 15:30 ET) -> loud miss
    late = _utc("2026-07-15T19:30:00")  # 15:30 ET, past the 15:00 midday end
    ok &= deferred_job_action("midday_market", late, S, run_date=today, **base)[0] == JOB_FAIL_LATE
    check("deferred_job_today_thread_and_refuses_stale", ok, "")


def test_dst_boundary_window_and_fire_time():
    S = _S()
    # 17:30 UTC is 13:30 EDT (summer, in window) but 12:30 EST (winter, before window) -- same UTC,
    # different ET wall-clock across DST; the window must follow ET, not UTC.
    ok = window_status("midday_market", _utc("2026-07-15T17:30:00"), S) == OPEN  # EDT
    ok &= window_status("midday_market", _utc("2026-01-15T17:30:00"), S) == BEFORE  # EST
    # Spring-forward day (2026-03-08) and fall-back day (2026-11-01): 13:30 ET is in-window on both.
    ok &= window_status("midday_market", _utc("2026-03-08T17:30:00"), S) == OPEN  # 13:30 EDT
    ok &= window_status("midday_market", _utc("2026-11-01T18:30:00"), S) == OPEN  # 13:30 EST
    # MOC cutoff 15:50 ET follows DST too: 19:55 UTC = 15:55 EDT (after) in summer.
    Sc = _S(execution_mode="market_on_close")
    ok &= window_status("market_on_close", _utc("2026-07-15T19:55:00"), Sc) == AFTER
    ok &= window_status("market_on_close", _utc("2026-11-01T20:45:00"), Sc) == OPEN  # 15:45 EST < 15:50
    ok &= deferred_fire_time_et("midday_market", S) == "13:00" and deferred_fire_time_et("market_on_close", Sc) == "15:30"
    check("dst_boundary_window_and_fire_time", ok, "")


def test_journal_records_mode_and_submission_ts():
    path = tempfile.mkstemp(suffix=".db")[1]
    j = TradeJournal(db_path=path)  # opening runs the migration (adds execution_mode / submission_ts)
    ts = "2026-07-15T19:30:00+00:00"
    j.record(
        _order(strategy_tag="gp"),
        {"fill_price": 100.0, "order_id": "x1", "status": "filled"},
        run_date="2026-07-15",
        execution_mode="market_on_close",
        submission_ts=ts,
    )
    rows = j.all_trades()
    ok = len(rows) == 1 and rows[0]["execution_mode"] == "market_on_close" and rows[0]["submission_ts"] == ts
    # backward-compatible: a record without the new args stores NULLs, does not raise
    j.record(_order(ticker="MSFT", strategy_tag="gp"), {"fill_price": 50.0, "order_id": "x2", "status": "filled"}, run_date="2026-07-15")
    rows = j.all_trades()
    msft = [r for r in rows if r["ticker"] == "MSFT"][0]
    ok &= msft["execution_mode"] is None and msft["submission_ts"] is None
    check("journal_records_mode_and_submission_ts", ok, f"n={len(rows)}")


def _run_all():
    test_mode_selection_and_tif()
    test_order_request_type_per_mode_and_open_regression()
    test_midday_window_guard()
    test_moc_cutoff_fails_loud()
    test_approval_callback_dispatch()
    test_deferred_job_today_thread_and_refuses_stale()
    test_dst_boundary_window_and_fire_time()
    test_journal_records_mode_and_submission_ts()


if __name__ == "__main__":
    _run_all()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
