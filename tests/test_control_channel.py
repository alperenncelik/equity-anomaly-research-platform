"""test_control_channel.py — interface-contract test for the ControlChannel abstraction.

A fake in-memory channel (inherits the shared inbound engine logic, records all outbound)
drives every operator action — /why, /status, /health, /halt, /resume, and a full
per-position approve→execute round-trip — with ZERO Telegram imports. This proves the
engine surface is fully transport-agnostic: another transport (web UI) only needs to
implement the four outbound methods.
"""

from __future__ import annotations

import asyncio

from control.channel import BaseControlChannel, ControlChannel


class FakeControlChannel(BaseControlChannel):
    """Records outbound; inherits inbound engine logic from BaseControlChannel."""

    def __init__(self):
        self.notifications: list[str] = []
        self.alerts: list[str] = []
        self.reports: list[str] = []
        self.approvals: list[dict] = []

    async def notify(self, text: str) -> None:
        self.notifications.append(text)

    async def alert(self, text: str) -> None:
        self.alerts.append(text)

    async def send_report(self, text: str) -> None:
        self.reports.append(text)

    async def present_approval(self, run_summary, positions, selected=None) -> None:
        self.approvals.append(
            {"summary": run_summary, "positions": list(positions), "selected": list(selected or [])}
        )


class FakeSnapshot:
    def __init__(self, values, nxt):
        self.values = values
        self.next = nxt


class FakeGraph:
    def __init__(self, snapshot, raise_on_stream=False):
        self._snap = snapshot
        self.updates: list[dict] = []
        self.streamed = False
        self._raise = raise_on_stream

    async def aget_state(self, config):
        return self._snap

    async def aupdate_state(self, config, patch):
        self.updates.append(patch)
        self._snap.values.update(patch)

    async def astream(self, inp, config=None):
        self.streamed = True
        if self._raise:
            raise RuntimeError("boom")
        yield {"execute_node": {"orders": []}}


def _signals():
    return [
        {"ticker": "AAA", "side": "long", "strategy": "pead", "size_usd": 5000.0},
        {"ticker": "BBB", "side": "short", "strategy": "pead", "size_usd": 5000.0},
    ]


def test_fake_satisfies_control_channel_protocol():
    assert isinstance(FakeControlChannel(), ControlChannel)  # structural contract


def test_halt_resume_through_channel():
    import control.switch as switch

    ch = FakeControlChannel()
    asyncio.run(ch.halt("looks wrong"))
    assert switch.get_switch().is_active() is False  # engine really halted
    assert any("deactivated" in t.lower() for t in ch.notifications)

    asyncio.run(ch.resume())
    assert switch.get_switch().is_active() is True
    assert any("re-activated" in t.lower() for t in ch.notifications)


def test_health_through_channel(monkeypatch):
    import control.health as health_mod

    monkeypatch.setattr(
        health_mod,
        "health_check",
        lambda **kw: {"overall": "ok", "checked_at": "t", "components": {}},
    )
    ch = FakeControlChannel()
    asyncio.run(ch.health())
    assert ch.reports and "OK" in ch.reports[0].upper()


def test_status_through_channel(monkeypatch):
    import connectors.brokers as brokers

    class FakeBroker:
        def get_account_snapshot(self):
            return {"equity": 100_000.0}

        def get_positions(self):
            return []

    monkeypatch.setattr(brokers, "get_broker", lambda: FakeBroker())
    ch = FakeControlChannel()
    asyncio.run(ch.status())
    assert ch.reports  # a status report was delivered through the channel


def test_why_through_channel(monkeypatch):
    import agents.why_explainer as we
    import graph.pipeline as pipeline

    monkeypatch.setattr(we, "build_why_report", lambda *a, **k: "WHY REPORT")
    state = {
        "portfolio_signals": _signals(),
        "pairs_signals": [],
        "pead_signals": [],
        "macro_regime": {},
    }
    monkeypatch.setattr(
        pipeline, "get_graph", lambda: FakeGraph(FakeSnapshot(state, ("human_gate_node",)))
    )
    ch = FakeControlChannel()
    asyncio.run(ch.why("run-x"))
    assert "WHY REPORT" in ch.reports


def test_why_no_brief_through_channel(monkeypatch):
    import graph.pipeline as pipeline

    monkeypatch.setattr(pipeline, "get_graph", lambda: FakeGraph(FakeSnapshot({}, ())))
    ch = FakeControlChannel()
    asyncio.run(ch.why("run-x"))
    assert any("No active brief" in t for t in ch.notifications)


def test_approve_execute_roundtrip_through_channel(monkeypatch):
    import graph.pipeline as pipeline

    g = FakeGraph(
        FakeSnapshot(
            {
                "portfolio_signals": _signals(),
                "briefing": "b",
                "risk_check": {},
                "macro_regime": {},
            },
            ("human_gate_node",),
        )
    )
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)
    ch = FakeControlChannel()

    asyncio.run(ch.approve_position("run-x", "AAA"))
    assert g.updates[-1]["selected_tickers"] == ["AAA"]
    assert ch.approvals[-1]["selected"] == ["AAA"]  # UI re-rendered via present_approval

    asyncio.run(ch.approve_position("run-x", "BBB"))
    assert g.updates[-1]["selected_tickers"] == ["AAA", "BBB"]
    asyncio.run(ch.reject_position("run-x", "AAA"))
    assert g.updates[-1]["selected_tickers"] == ["BBB"]

    asyncio.run(ch.execute_selected("run-x"))
    assert g.streamed is True  # resumed → reaches execute
    assert any("Executing selected" in t for t in ch.notifications)
    approved_update = [u for u in g.updates if u.get("approved") is True][-1]
    assert approved_update["selected_tickers"] == ["BBB"]  # only the approved subset


def test_execute_on_closed_run_through_channel(monkeypatch):
    import graph.pipeline as pipeline

    g = FakeGraph(FakeSnapshot({"portfolio_signals": _signals()}, ()))  # next empty → closed
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)
    ch = FakeControlChannel()

    asyncio.run(ch.execute_selected("run-x"))
    assert g.streamed is False  # not resumed
    assert any("already closed" in t for t in ch.notifications)
    assert not any(u.get("approved") is True for u in g.updates)


def test_cancel_through_channel(monkeypatch):
    import graph.pipeline as pipeline

    g = FakeGraph(FakeSnapshot({"portfolio_signals": _signals()}, ("human_gate_node",)))
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)
    ch = FakeControlChannel()

    asyncio.run(ch.cancel("run-x"))
    assert g.streamed is False
    assert g.updates[-1]["approved"] is False
    assert any("Cancelled" in t for t in ch.notifications)
