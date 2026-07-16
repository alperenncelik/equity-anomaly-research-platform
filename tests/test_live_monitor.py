"""
test_live_monitor.py — live risk monitor data-sanity + anti-runaway guards.

Network-free with injected fakes. Covers:
  * an implausible (~-100%) unrealised P&L is treated as bad data → NO close,
    alerted once per session;
  * a normal stop-loss breach still closes;
  * a name whose close never clears trips the circuit-breaker after
    live_close_max_attempts and stops resubmitting every cycle (the runaway).
"""

import asyncio
import sys
from types import SimpleNamespace

import risk.close_guard as close_guard
import risk.live_monitor as lm
from config.settings import reload_settings

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _pos(symbol, plpc):
    return SimpleNamespace(symbol=symbol, unrealized_plpc=str(plpc))


class FakeBroker:
    def __init__(self, positions, equity=100_000.0, clears=False):
        self._positions = positions
        self._equity = equity
        self._clears = clears  # True → close_position actually removes the position
        self.closed = []
        self.cancelled = 0
        self.open_orders = []  # symbols with a resting order

    def get_account_equity(self):
        return self._equity

    def get_positions(self):
        return list(self._positions)

    def get_open_orders(self):
        return [SimpleNamespace(symbol=s) for s in self.open_orders]

    def close_position(self, symbol):
        self.closed.append(symbol)
        if self._clears:  # confirmed flatten → position gone; else it persists (reject)
            self._positions = [p for p in self._positions if getattr(p, "symbol", None) != symbol]

    def cancel_all_orders(self):
        self.cancelled += 1
        return 0


class FakeChannel:
    def __init__(self):
        self.msgs = []

    async def notify(self, msg):
        self.msgs.append(msg)


class FakeJournal:
    """Journal stub for symbol -> strategy resolution. `tags` maps ticker -> strategy_tag
    (e.g. {"TARS": "gp:2026-07", "NKE": "pead:e1"}); default empty = every name unresolved
    (so the per-name stop stays active, matching pre-exemption behaviour)."""

    def __init__(self, tags=None):
        self._rows = [{"ticker": tk, "strategy_tag": tag} for tk, tag in (tags or {}).items()]

    def all_trades(self):
        return list(self._rows)


def _install(broker, channel, journal=None):
    """Point live_monitor's singletons at fakes; return a restore callable."""
    o_broker, o_chan, o_journal = lm.get_broker, lm.get_control_channel, lm.get_journal
    j = journal if journal is not None else FakeJournal()
    lm.get_broker = lambda: broker
    lm.get_control_channel = lambda: channel
    lm.get_journal = lambda: j
    lm.reset_session()
    close_guard.reset_close_guard()

    def restore():
        lm.get_broker, lm.get_control_channel, lm.get_journal = o_broker, o_chan, o_journal
        lm.reset_session()
        close_guard.reset_close_guard()

    return restore


reload_settings()  # defaults: single_position_stop 0.08, max_plausible_loss 0.95, max_attempts 3


def test_implausible_loss_not_closed():
    broker = FakeBroker([_pos("BB", -1.0)])  # -100% → phantom/bad data
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
        asyncio.run(lm.run_live_risk_check())  # second cycle: still no close, no re-alert
    finally:
        restore()
    ok = broker.closed == [] and sum("BAD DATA" in m for m in chan.msgs) == 1
    check("implausible_loss_not_closed", ok, f"closed={broker.closed} msgs={len(chan.msgs)}")


def test_normal_stop_still_closes():
    broker = FakeBroker([_pos("NKE", -0.12)])  # -12% real loss ≥ 8% stop
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = broker.closed == ["NKE"] and any("STOP-LOSS" in m for m in chan.msgs)
    check("normal_stop_still_closes", ok, f"closed={broker.closed}")


def test_gp_name_not_stopped_by_per_name_stop():
    # A gp factor name past the -8% per-name stop (e.g. TARS -8.01%) must NOT be closed:
    # the monthly cross-sectional factor book is exempt (governed by the rolling HWM DD
    # monitor + monthly rebalance), unlike the small pead/pairs books.
    broker = FakeBroker([_pos("TARS", -0.0801)])  # just past the 8% stop
    chan = FakeChannel()
    restore = _install(broker, chan, journal=FakeJournal({"TARS": "gp:2026-07"}))
    try:
        asyncio.run(lm.run_live_risk_check())
        asyncio.run(lm.run_live_risk_check())  # second cycle: still no close, logged once
    finally:
        restore()
    ok = broker.closed == [] and not any("STOP-LOSS" in m for m in chan.msgs)
    check("gp_name_not_stopped_by_per_name_stop", ok, f"closed={broker.closed}")


def test_pead_name_still_stopped_with_exemption_wired():
    # The exemption is gp-specific: a pead name past the stop is STILL closed (its
    # strategy is in the governed set).
    broker = FakeBroker([_pos("NKE", -0.12)])
    chan = FakeChannel()
    restore = _install(broker, chan, journal=FakeJournal({"NKE": "pead:e1"}))
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = broker.closed == ["NKE"] and any("STOP-LOSS" in m for m in chan.msgs)
    check("pead_name_still_stopped_with_exemption_wired", ok, f"closed={broker.closed}")


def test_unresolved_name_keeps_stop_failsafe():
    # A name the journal cannot resolve keeps the per-name stop (fail-safe: only a
    # POSITIVELY non-governed strategy is exempted).
    broker = FakeBroker([_pos("ZZZ", -0.12)])  # empty journal -> unresolved
    chan = FakeChannel()
    restore = _install(broker, chan)  # default FakeJournal() is empty
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = broker.closed == ["ZZZ"] and any("STOP-LOSS" in m for m in chan.msgs)
    check("unresolved_name_keeps_stop_failsafe", ok, f"closed={broker.closed}")


def test_repeated_uncleared_close_trips_breaker():
    # A stop-breaching name whose close never clears must stop resubmitting after
    # max_attempts (3), not fire every 60s cycle (the incident).
    broker = FakeBroker([_pos("BB", -0.50)])  # plausible but severe → real stop
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        for _ in range(6):  # six 60s cycles
            asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = len(broker.closed) == 3 and any("circuit" in m.lower() for m in chan.msgs)
    check("repeated_uncleared_close_trips_breaker", ok, f"closes={broker.closed}")


def test_open_order_blocks_resubmit():
    # If a close order is already resting for the name, don't stack another.
    broker = FakeBroker([_pos("BB", -0.50)])
    broker.open_orders = ["BB"]
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    check("open_order_blocks_resubmit", broker.closed == [], f"closed={broker.closed}")


class OrderBroker:
    """Broker that models order lifecycle, so a test can assert the just-submitted
    flatten is NOT canceled by cleanup. close_position creates a 'flatten' order;
    cancel_orders_for cancels only one symbol's open orders; cancel_all_orders
    cancels EVERY open order (the account-wide primitive that used to kill the
    flatten). `ops` records the call order to prove cancel-before-close."""

    def __init__(self, positions, resting=(), equity=100_000.0):
        self._positions = positions
        self._equity = equity
        self._next = 0
        self.orders = []  # {id, symbol, status, kind}
        self.ops = []
        for sym in resting:
            self.orders.append(
                {"id": self._id(), "symbol": sym, "status": "open", "kind": "resting"}
            )

    def _id(self):
        self._next += 1
        return f"o{self._next}"

    def get_account_equity(self):
        return self._equity

    def get_positions(self):
        return list(self._positions)

    def get_open_orders(self):
        return [SimpleNamespace(symbol=o["symbol"]) for o in self.orders if o["status"] == "open"]

    def cancel_orders_for(self, symbol):
        self.ops.append(f"cancel_orders_for:{symbol}")
        n = 0
        for o in self.orders:
            if o["symbol"] == symbol and o["status"] == "open":
                o["status"] = "canceled"
                n += 1
        return n

    def cancel_all_orders(self):
        self.ops.append("cancel_all_orders")
        n = sum(1 for o in self.orders if o["status"] == "open")
        for o in self.orders:
            if o["status"] == "open":
                o["status"] = "canceled"
        return n

    def close_position(self, symbol):
        self.ops.append(f"close:{symbol}")
        self.orders.append(
            {"id": self._id(), "symbol": symbol, "status": "open", "kind": "flatten"}
        )

    def flatten_status(self, symbol):
        fl = [o for o in self.orders if o["symbol"] == symbol and o["kind"] == "flatten"]
        return fl[-1]["status"] if fl else None


def test_flatten_survives_cleanup_and_cancel_before_close():
    # The just-submitted flatten must SURVIVE cleanup (the old close-then-cancel_all
    # ordering canceled it, 0 fill), and cleanup must run BEFORE the close and never
    # be the account-wide cancel_all_orders. (A stale resting order would instead be
    # handled by the CloseGuard's open-order suppression, tested separately.)
    broker = OrderBroker([_pos("PENG", -0.20)])
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = (
        broker.flatten_status("PENG") == "open"  # flatten NOT canceled by its own cleanup
        and broker.ops == ["cancel_orders_for:PENG", "close:PENG"]  # cancel BEFORE close
        and "cancel_all_orders" not in broker.ops  # never account-wide around a flatten
    )
    check("flatten_survives_cleanup_and_cancel_before_close", ok, f"ops={broker.ops}")


def test_two_stops_one_cycle_neither_flatten_canceled():
    # Two names stop in the same cycle; per-symbol cleanup must not let one name's
    # cancel kill the other's flatten (the account-wide-cancel cross-cancel bug).
    broker = OrderBroker([_pos("PENG", -0.20), _pos("ACME", -0.15)])
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = broker.flatten_status("PENG") == "open" and broker.flatten_status("ACME") == "open"
    check("two_stops_one_cycle_neither_flatten_canceled", ok, f"ops={broker.ops}")


def test_stop_says_closed_only_when_position_clears():
    # The flatten actually clears -> the message truthfully says "Position closed".
    broker = FakeBroker([_pos("NKE", -0.12)], clears=True)
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = (
        broker.closed == ["NKE"]
        and any("Position closed at market" in m for m in chan.msgs)
        and not any("not yet confirmed" in m for m in chan.msgs)
    )
    check("stop_says_closed_only_when_position_clears", ok, f"msgs={chan.msgs}")


def test_stop_says_submitted_when_not_cleared():
    # The flatten does NOT clear (squeeze/reject) -> must NOT claim it closed.
    broker = FakeBroker([_pos("PENG", -0.20)])  # clears=False -> position persists
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = (
        broker.closed == ["PENG"]
        and any("not yet confirmed" in m for m in chan.msgs)
        and not any("Position closed at market" in m for m in chan.msgs)
    )
    check("stop_says_submitted_when_not_cleared", ok, f"msgs={chan.msgs}")


def test_stop_submit_failure_reported_truthfully():
    # A real broker submit failure is reported as a SUBMIT failure (not a close), and
    # the breaker is not tripped (no order went out).
    class Boom(FakeBroker):
        def close_position(self, symbol):
            raise RuntimeError("submit rejected")

    broker = Boom([_pos("XYZ", -0.20)])
    chan = FakeChannel()
    restore = _install(broker, chan)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore()
    ok = (
        broker.closed == []
        and any("FAILED to submit" in m for m in chan.msgs)
        and not any("Position closed at market" in m for m in chan.msgs)
        and not any("CIRCUIT-BREAKER" in m for m in chan.msgs)
    )
    check("stop_submit_failure_reported_truthfully", ok, f"msgs={chan.msgs}")


# ── Rolling high-water-mark drawdown monitor ──────────────────────────────────
import json as _json  # noqa: E402
import os as _os  # noqa: E402
import tempfile as _tempfile  # noqa: E402

import risk.rolling_drawdown as rdd  # noqa: E402


def _seed_guard(hwm=None, halted=False):
    """A guard backed by a fresh temp state file (optionally pre-seeded)."""
    path = _os.path.join(_tempfile.mkdtemp(), "rolling_dd_state.json")
    if hwm is not None:
        with open(path, "w") as f:
            _json.dump({"hwm": hwm, "halted": halted}, f)
    return rdd.RollingDrawdownGuard(path=path), path


def _install_guard(guard):
    o = lm.get_rolling_dd_guard
    lm.get_rolling_dd_guard = lambda: guard
    return lambda: setattr(lm, "get_rolling_dd_guard", o)


class LiqBroker(FakeBroker):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.liquidated = 0

    def liquidate_all(self):
        self.liquidated += 1
        return 0


def test_rolling_dd_breach_halts_cancels_no_liquidate():
    # Peak 125k was reached in a PRIOR session; today's equity 100k is flat intraday
    # (no session breach) but -20% vs the rolling HWM -> rolling breach.
    guard, path = _seed_guard(hwm=125_000.0)
    broker = LiqBroker([], equity=100_000.0)  # no positions
    chan = FakeChannel()
    restore = _install(broker, chan)
    restore_g = _install_guard(guard)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore_g()
        restore()
    ok = (
        guard.is_halted()  # HALTED
        and _json.load(open(path))["halted"] is True  # persisted
        and broker.cancelled == 1  # orders cancelled
        and broker.liquidated == 0  # NOT liquidated by default
        and any("ROLLING DRAWDOWN" in m for m in chan.msgs)  # alerted
    )
    check("rolling_dd_breach_halts_cancels_no_liquidate", ok, f"msgs={len(chan.msgs)}")


def test_rolling_dd_breach_liquidates_when_configured():
    from dataclasses import replace

    guard, _ = _seed_guard(hwm=125_000.0)
    broker = LiqBroker([], equity=100_000.0)
    chan = FakeChannel()
    restore = _install(broker, chan)
    restore_g = _install_guard(guard)
    o_lim = lm.get_risk_limits
    liq_limits = replace(o_lim(), rolling_dd_liquidate=True)
    lm.get_risk_limits = lambda: liq_limits
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        lm.get_risk_limits = o_lim
        restore_g()
        restore()
    ok = guard.is_halted() and broker.liquidated == 1
    check("rolling_dd_breach_liquidates_when_configured", ok, f"liq={broker.liquidated}")


def test_rolling_dd_no_breach_below_limit():
    # -10% vs HWM (< 20% limit) -> no breach, not halted, no cancel.
    guard, _ = _seed_guard(hwm=110_000.0)
    broker = LiqBroker([], equity=100_000.0)
    chan = FakeChannel()
    restore = _install(broker, chan)
    restore_g = _install_guard(guard)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore_g()
        restore()
    ok = (not guard.is_halted()) and broker.cancelled == 0 and not chan.msgs
    check("rolling_dd_no_breach_below_limit", ok, "")


def test_rolling_dd_still_governs_gp():
    # The per-name stop is exempted for gp, but the PORTFOLIO-level rolling HWM drawdown
    # monitor still governs a gp book: with a gp name held and equity -20% vs the HWM,
    # the rolling monitor halts + cancels; the gp name is NOT per-name stopped.
    guard, path = _seed_guard(hwm=125_000.0)
    broker = LiqBroker([_pos("TARS", -0.09)], equity=100_000.0)  # -20% vs HWM; gp name held
    chan = FakeChannel()
    restore = _install(broker, chan, journal=FakeJournal({"TARS": "gp:2026-07"}))
    restore_g = _install_guard(guard)
    try:
        asyncio.run(lm.run_live_risk_check())
    finally:
        restore_g()
        restore()
    ok = (
        guard.is_halted()  # rolling monitor governs gp: HALTED
        and _json.load(open(path))["halted"] is True  # persisted
        and broker.cancelled == 1  # orders cancelled
        and broker.closed == []  # gp name NOT per-name stopped
        and any("ROLLING DRAWDOWN" in m for m in chan.msgs)
    )
    check("rolling_dd_still_governs_gp", ok, f"halted={guard.is_halted()} closed={broker.closed}")


if __name__ == "__main__":
    test_implausible_loss_not_closed()
    test_normal_stop_still_closes()
    test_gp_name_not_stopped_by_per_name_stop()
    test_pead_name_still_stopped_with_exemption_wired()
    test_unresolved_name_keeps_stop_failsafe()
    test_repeated_uncleared_close_trips_breaker()
    test_open_order_blocks_resubmit()
    test_flatten_survives_cleanup_and_cancel_before_close()
    test_two_stops_one_cycle_neither_flatten_canceled()
    test_stop_says_closed_only_when_position_clears()
    test_stop_says_submitted_when_not_cleared()
    test_stop_submit_failure_reported_truthfully()
    test_rolling_dd_breach_halts_cancels_no_liquidate()
    test_rolling_dd_breach_liquidates_when_configured()
    test_rolling_dd_no_breach_below_limit()
    test_rolling_dd_still_governs_gp()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} live-monitor checks passed")
    sys.exit(0 if passed == len(results) else 1)
