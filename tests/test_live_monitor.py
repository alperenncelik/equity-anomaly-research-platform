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
    def __init__(self, positions, equity=100_000.0):
        self._positions = positions
        self._equity = equity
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
        self.closed.append(symbol)  # does NOT clear the position (simulates reject)

    def cancel_all_orders(self):
        self.cancelled += 1
        return 0


class FakeChannel:
    def __init__(self):
        self.msgs = []

    async def notify(self, msg):
        self.msgs.append(msg)


def _install(broker, channel):
    """Point live_monitor's singletons at fakes; return a restore callable."""
    o_broker, o_chan = lm.get_broker, lm.get_control_channel
    lm.get_broker = lambda: broker
    lm.get_control_channel = lambda: channel
    lm.reset_session()
    close_guard.reset_close_guard()

    def restore():
        lm.get_broker, lm.get_control_channel = o_broker, o_chan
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


if __name__ == "__main__":
    test_implausible_loss_not_closed()
    test_normal_stop_still_closes()
    test_repeated_uncleared_close_trips_breaker()
    test_open_order_blocks_resubmit()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} live-monitor checks passed")
    sys.exit(0 if passed == len(results) else 1)
