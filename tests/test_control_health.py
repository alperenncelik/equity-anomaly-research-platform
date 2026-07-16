"""test_control_health.py — OFFLINE tests for health checks, alerts, and heartbeats
(network-free: fake broker / redis / market-data; no real services).

Covers:
  * health report shape + all-ok, JSON-safe, native types;
  * unavailable-component path — an error reports status="unavailable" with the error
    string (NO fabrication) and makes the overall report "degraded";
  * stalled-loop detection via an old live-loop heartbeat (→ "stale" → degraded);
  * heartbeat "unknown" when never recorded; kill-switch halted/unavailable reflected;
  * ControlStore heartbeat roundtrip + best-effort write;
  * notify_alert is invoked when an automated loop catches an exception, and is itself
    best-effort (a failing sender never raises) and de-duped.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

from config.settings import get_settings
from control.health import format_health_report, health_check
from control.store import ControlStore
from control.switch import KillSwitch

NOW = datetime(2026, 7, 2, 15, 0, 0, tzinfo=timezone.utc)


class FakeBroker:
    def __init__(self, equity=100_597.55, boom=False):
        self._equity = equity
        self._boom = boom

    def get_account_equity(self):
        if self._boom:
            raise ConnectionError("broker down")
        return self._equity


class FakeMD:
    def get_fred_latest(self, series_id, fallback=0.0):
        return 15.0


class FakeStore:
    """Reachable store with a controllable heartbeat map."""

    def __init__(self, heartbeats=None):
        self._hb = heartbeats or {}

    def ping(self):
        return True

    def read_heartbeat(self, name):
        return self._hb.get(name)


class FailingStore:
    def ping(self):
        raise ConnectionError("redis down")

    def read_heartbeat(self, name):
        raise ConnectionError("redis down")


class FakeRedis:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v
        return True


class FailingRedis:
    def get(self, k):
        raise ConnectionError("down")

    def set(self, k, v):
        raise ConnectionError("down")


def _active_switch():
    return KillSwitch(client=FakeRedis(), key="t")


def _hb(seconds_ago):
    return (NOW - timedelta(seconds=seconds_ago)).isoformat()


# ── health: happy path ────────────────────────────────────────────────────────


def test_health_all_ok_shape_and_json_safe():
    store = FakeStore({"live_risk_loop": _hb(30), "pipeline": _hb(3600)})
    rep = health_check(
        broker=FakeBroker(), market_data=FakeMD(), store=store, switch=_active_switch(), now=NOW
    )
    assert rep["overall"] == "ok"
    assert set(rep["components"]) == {
        "broker",
        "redis",
        "market_data",
        "live_loop",
        "pipeline",
        "control_switch",
    }
    assert rep["components"]["broker"] == {"status": "ok", "equity_usd": 100_597.55}
    assert rep["components"]["live_loop"]["status"] == "ok"
    assert rep["components"]["control_switch"]["status"] == "active"
    json.dumps(rep)  # JSON-safe (native types only)
    assert isinstance(format_health_report(rep), str)


# ── health: unavailable component (no fabrication) ────────────────────────────


def test_health_unavailable_broker_no_fabrication():
    store = FakeStore({"live_risk_loop": _hb(30)})
    rep = health_check(
        broker=FakeBroker(boom=True),
        market_data=FakeMD(),
        store=store,
        switch=_active_switch(),
        now=NOW,
    )
    b = rep["components"]["broker"]
    assert b["status"] == "unavailable" and "broker down" in b["error"]
    assert "equity_usd" not in b  # never a fabricated number
    assert rep["overall"] == "degraded"
    json.dumps(rep)


def test_health_store_and_heartbeats_unavailable():
    rep = health_check(
        broker=FakeBroker(),
        market_data=FakeMD(),
        store=FailingStore(),
        switch=_active_switch(),
        now=NOW,
    )
    assert rep["components"]["redis"]["status"] == "unavailable"
    assert rep["components"]["live_loop"]["status"] == "unavailable"
    assert rep["components"]["pipeline"]["status"] == "unavailable"
    assert rep["overall"] == "degraded"


# ── health: stalled-loop detection ────────────────────────────────────────────


def test_health_detects_stalled_live_loop():
    # live-loop heartbeat older than the 180s threshold → stale → degraded.
    store = FakeStore({"live_risk_loop": _hb(999), "pipeline": _hb(3600)})
    rep = health_check(
        broker=FakeBroker(), market_data=FakeMD(), store=store, switch=_active_switch(), now=NOW
    )
    assert rep["components"]["live_loop"]["status"] == "stale"
    assert rep["components"]["live_loop"]["age_sec"] == 999.0
    assert rep["overall"] == "degraded"


# ── health: cadence-aware pipeline staleness ──────────────────────────────────


def test_health_pipeline_monthly_gp_not_stale_between_rebalances(monkeypatch):
    # GP rebalances MONTHLY (first trading day of month): a pipeline heartbeat 7 days
    # old is fresh for that cadence -> pipeline ok, overall ok (no false "stale").
    import control.health as health_mod

    s = get_settings().model_copy(update={"live_strategies": ["gp"]})
    monkeypatch.setattr(health_mod, "get_settings", lambda: s)
    store = FakeStore({"live_risk_loop": _hb(30), "pipeline": _hb(7 * 86400)})
    rep = health_check(
        broker=FakeBroker(), market_data=FakeMD(), store=store, switch=_active_switch(), now=NOW
    )
    assert rep["components"]["pipeline"]["status"] == "ok"
    assert rep["overall"] == "ok"


def test_health_pipeline_daily_book_still_stale_after_7_days(monkeypatch):
    # A DAILY pead/pairs book keeps the tight threshold: a 7-day-old pipeline heartbeat
    # is genuinely stale -> degraded (the cadence-aware change must not mask this).
    import control.health as health_mod

    s = get_settings().model_copy(update={"live_strategies": ["pead", "pairs"]})
    monkeypatch.setattr(health_mod, "get_settings", lambda: s)
    store = FakeStore({"live_risk_loop": _hb(30), "pipeline": _hb(7 * 86400)})
    rep = health_check(
        broker=FakeBroker(), market_data=FakeMD(), store=store, switch=_active_switch(), now=NOW
    )
    assert rep["components"]["pipeline"]["status"] == "stale"
    assert rep["overall"] == "degraded"


def test_health_heartbeat_unknown_when_never_recorded():
    store = FakeStore({})  # no ticks written yet
    rep = health_check(
        broker=FakeBroker(), market_data=FakeMD(), store=store, switch=_active_switch(), now=NOW
    )
    assert rep["components"]["live_loop"] == {"status": "unknown", "last": None}
    # unknown is not "bad" → overall stays ok (nothing is broken, just no run yet)
    assert rep["overall"] == "ok"


def test_health_reflects_halted_switch():
    sw = KillSwitch(client=FakeRedis(), key="t")
    sw.halt("manual stop")
    store = FakeStore({"live_risk_loop": _hb(30), "pipeline": _hb(3600)})
    rep = health_check(broker=FakeBroker(), market_data=FakeMD(), store=store, switch=sw, now=NOW)
    cs = rep["components"]["control_switch"]
    assert cs["status"] == "halted" and cs["reason"] == "manual stop"
    assert rep["overall"] == "ok"  # a deliberate halt is not "degraded"


def test_health_switch_unavailable_is_degraded():
    rep = health_check(
        broker=FakeBroker(),
        market_data=FakeMD(),
        store=FakeStore({"live_risk_loop": _hb(30), "pipeline": _hb(3600)}),
        switch=KillSwitch(client=FailingRedis(), key="t"),
        now=NOW,
    )
    assert rep["components"]["control_switch"]["status"] == "unavailable"
    assert rep["overall"] == "degraded"


# ── control store: heartbeats ─────────────────────────────────────────────────


def test_store_heartbeat_roundtrip():
    store = ControlStore(client=FakeRedis())
    assert store.read_heartbeat("live_risk_loop") is None
    assert store.record_heartbeat("live_risk_loop", "2026-07-02T15:00:00+00:00") is True
    assert store.read_heartbeat("live_risk_loop") == "2026-07-02T15:00:00+00:00"


def test_store_heartbeat_write_is_best_effort():
    store = ControlStore(client=FailingRedis())
    # A heartbeat write must never crash the loop it monitors → returns False, no raise.
    assert store.record_heartbeat("live_risk_loop") is False


# ── alerts ────────────────────────────────────────────────────────────────────


def test_notify_alert_invoked_on_live_loop_exception(monkeypatch):
    import control.alerts as al
    import scheduler

    sent = []

    async def fake_sender(text):
        sent.append(text)

    al.set_alert_sender(fake_sender)

    async def boom():
        raise RuntimeError("kaboom")

    async def noop():
        return None

    monkeypatch.setattr(scheduler, "run_live_risk_check", boom)
    monkeypatch.setattr(scheduler, "_run_position_exits", noop)

    # Switch is ACTIVE by default (conftest) → the cycle runs and catches boom.
    asyncio.run(scheduler._run_risk_and_exits())
    assert any("Live risk check ERROR" in t and "kaboom" in t for t in sent)


def test_notify_alert_is_best_effort_and_deduped():
    import control.alerts as al

    calls = {"n": 0}

    async def flaky_sender(text):
        calls["n"] += 1
        raise RuntimeError("telegram down")

    al.set_alert_sender(flaky_sender)
    al.reset_alert_dedupe()
    # A failing sender must NOT raise into the caller (it reports a caught error).
    assert asyncio.run(al.notify_alert("boom")) is False
    assert calls["n"] == 1

    # Once a message sends, an identical one within the window is de-duped (not resent).
    ok = {"n": 0}

    async def ok_sender(text):
        ok["n"] += 1

    al.set_alert_sender(ok_sender)
    al.reset_alert_dedupe()
    assert asyncio.run(al.notify_alert("same")) is True
    assert asyncio.run(al.notify_alert("same")) is False  # de-duped
    assert ok["n"] == 1
