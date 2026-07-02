"""test_control_switch.py — OFFLINE tests for the global kill switch, network-free
(fake Redis / fake broker; no real Redis, no broker, no LLM).

Covers:
  * KillSwitch: default active, halt/resume roundtrip, JSON-safe state, FAIL-CLOSED on a
    Redis error (is_active → False; writes raise ControlUnavailable), malformed value;
  * wiring: halted → execute_node stands down and the broker is NOT called; active →
    execute_node proceeds (default behavior preserved);
  * wiring: halted → the live-monitor cycle skips BOTH risk check and exits; active runs
    both; halted → the morning pipeline skips (graph never streamed, broker not touched).
"""

from __future__ import annotations

import asyncio
import json

from control.switch import ControlUnavailable, KillSwitch

KEY = "test:hedge_fund:control:active"


class FakeRedis:
    """Minimal dict-backed stand-in (get/set), like redis with decode_responses=True."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, k):
        return self.store.get(k)

    def set(self, k, v):
        self.store[k] = v
        return True


class FailingRedis:
    """A Redis whose every call raises — the unreachable-control-plane case."""

    def get(self, k):
        raise ConnectionError("redis down")

    def set(self, k, v):
        raise ConnectionError("redis down")


def _sw(client) -> KillSwitch:
    return KillSwitch(client=client, key=KEY)


# ── KillSwitch unit ───────────────────────────────────────────────────────────


def test_default_is_active():
    sw = _sw(FakeRedis())
    assert sw.is_active() is True  # no flag set → active by default
    st = sw.get_state()
    assert st["active"] is True and st["available"] is True and st["changed_at"] is None
    json.dumps(st)  # JSON-safe


def test_halt_resume_roundtrip():
    sw = _sw(FakeRedis())
    ret = sw.halt("looks wrong")
    assert ret["active"] is False and ret["reason"] == "looks wrong"
    assert isinstance(ret["changed_at"], str)  # native / JSON-safe
    assert sw.is_active() is False
    st = sw.get_state()
    assert st == {
        "active": False,
        "reason": "looks wrong",
        "changed_at": ret["changed_at"],
        "available": True,
    }
    json.dumps(st)
    sw.resume()
    assert sw.is_active() is True
    assert sw.get_state()["reason"] == ""


def test_fail_closed_on_redis_error():
    sw = _sw(FailingRedis())
    # A kill switch must never keep trading when it can't confirm state → fail CLOSED.
    assert sw.is_active() is False
    st = sw.get_state()
    assert st["active"] is False and st["available"] is False and "error" in st
    json.dumps(st)
    # Writes surface the failure (operator is told it did NOT persist).
    raised = False
    try:
        sw.halt("x")
    except ControlUnavailable:
        raised = True
    assert raised


def test_malformed_value_defaults_active():
    r = FakeRedis()
    r.store[KEY] = "not-json"  # reachable Redis, garbage value
    assert _sw(r).is_active() is True  # default active (not a deliberate halt)


# ── wiring: execute_node ──────────────────────────────────────────────────────


# NOTE: the autouse fixture in conftest.py sets an ACTIVE switch (fresh, per-test).
# These tests HALT that switch via get_switch().halt(...) rather than replacing the
# singleton, so nothing leaks into later tests (the switch instance is per-test).


def test_execute_node_halted_stands_down(monkeypatch):
    import connectors.brokers as brokers
    import control.switch as cs
    import graph.nodes as nodes

    cs.get_switch().halt("kill")  # halt the per-test switch

    calls = {"submit": 0}

    class FakeBroker:
        def submit_orders(self, orders):
            calls["submit"] += 1
            return []

    monkeypatch.setattr(brokers, "get_broker", lambda: FakeBroker())

    out = nodes.execute_node({"portfolio_signals": [], "briefing": ""})
    assert out == {"orders": [], "execution_report": "Halted — no orders submitted."}
    assert calls["submit"] == 0  # broker NEVER called while halted


def test_execute_node_active_proceeds(monkeypatch):
    import agents.compliance_agent as comp
    import graph.nodes as nodes

    # Switch is ACTIVE by default (conftest). Block at compliance so the node returns
    # quickly (network-free) — the point is it PASSES the kill-switch guard when active
    # (default behavior preserved). A non-empty position list is needed so execution
    # reaches compliance (an empty approved subset would short-circuit earlier).
    monkeypatch.setattr(comp, "pre_trade_check", lambda **kw: (False, "nope"))

    state = {
        "portfolio_signals": [
            {
                "ticker": "AAA",
                "weight": 0.05,
                "side": "long",
                "strategy": "pead",
                "size_usd": 5000.0,
            }
        ],
        "briefing": "x",
    }
    out = nodes.execute_node(state)
    assert "Halted" not in out["execution_report"]
    assert "BLOCKED by compliance" in out["execution_report"]


# ── wiring: scheduler live loop + morning pipeline ────────────────────────────


def test_live_cycle_halted_skips_both(monkeypatch):
    import control.switch as cs
    import scheduler

    cs.get_switch().halt("kill")

    calls = {"risk": 0, "exits": 0}

    async def fake_risk():
        calls["risk"] += 1

    async def fake_exits():
        calls["exits"] += 1

    monkeypatch.setattr(scheduler, "run_live_risk_check", fake_risk)
    monkeypatch.setattr(scheduler, "_run_position_exits", fake_exits)

    asyncio.run(scheduler._run_risk_and_exits())
    assert calls == {"risk": 0, "exits": 0}  # neither runs while halted


def test_live_cycle_active_runs_both(monkeypatch):
    import scheduler

    # Switch is ACTIVE by default (conftest).
    calls = {"risk": 0, "exits": 0}

    async def fake_risk():
        calls["risk"] += 1

    async def fake_exits():
        calls["exits"] += 1

    monkeypatch.setattr(scheduler, "run_live_risk_check", fake_risk)
    monkeypatch.setattr(scheduler, "_run_position_exits", fake_exits)

    asyncio.run(scheduler._run_risk_and_exits())
    assert calls == {"risk": 1, "exits": 1}  # default behavior preserved


def test_morning_pipeline_halted_skips(monkeypatch):
    import control.switch as cs
    import scheduler

    cs.get_switch().halt("kill")

    def boom():
        raise AssertionError("broker called while halted")

    monkeypatch.setattr(scheduler, "get_broker", boom)

    streamed = {"n": 0}

    class FakeGraph:
        async def astream(self, *a, **k):
            streamed["n"] += 1
            yield {}

    monkeypatch.setattr(scheduler, "GRAPH", FakeGraph())

    asyncio.run(scheduler.job_morning_pipeline())  # must return without touching either
    assert streamed["n"] == 0  # graph never streamed while halted


if __name__ == "__main__":
    import sys

    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn() if fn.__code__.co_argcount == 0 else None
    print(f"ran {sum(1 for f in fns if f.__code__.co_argcount == 0)} no-arg tests")
    sys.exit(0)
