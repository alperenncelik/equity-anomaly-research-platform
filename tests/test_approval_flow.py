"""test_approval_flow.py — OFFLINE tests for per-position approval (PART 1) and the
approval→execute seam. Network-free: execute_node's IO leaves are patched to fakes, and
the LangGraph state/stream is faked with a counting resume.
"""

from __future__ import annotations

import asyncio

import graph.nodes as nodes

# ── execute_node: per-position subset filter ──────────────────────────────────


def _patch_execute_deps(monkeypatch):
    """Patch execute_node's downstream leaves so it runs network-free. Returns the list
    of tickers actually submitted to the broker."""
    import agents.compliance_agent as comp
    import analytics.trade_journal as tj
    import connectors.brokers as brokers
    import connectors.order_builder as ob
    import connectors.telegram_connector as tg

    submitted: list[str] = []

    monkeypatch.setattr(comp, "pre_trade_check", lambda **kw: (True, "ok"))
    monkeypatch.setattr(
        ob, "signals_to_orders",
        lambda sigs: [
            {"ticker": s["ticker"], "side": "buy", "qty": 1, "order_type": "market",
             "limit_price": None, "strategy_tag": s["strategy"]}
            for s in sigs
        ],
    )
    monkeypatch.setattr(ob, "drop_held_orders", lambda orders, broker: orders)

    class FakeBroker:
        def submit_orders(self, orders):
            submitted.extend(o["ticker"] for o in orders)
            return [{"ticker": o["ticker"], "filled": True, "order_id": "sim", "error": None}
                    for o in orders]

    monkeypatch.setattr(brokers, "get_broker", lambda: FakeBroker())
    monkeypatch.setattr(tg, "send_execution_report_sync", lambda r: None)

    class FakeJournal:
        def record(self, *a, **k): ...
        def record_observation(self, *a, **k): ...

    monkeypatch.setattr(tj, "get_journal", lambda: FakeJournal())
    monkeypatch.setattr(tj, "build_observations", lambda *a, **k: [])
    return submitted


def _state(selected=None):
    s = {
        "run_date": "2026-07-02",
        "capital_usd": 100_000.0,
        "briefing": "brief",
        "portfolio_signals": [
            {"ticker": "AAA", "weight": 0.05, "side": "long", "strategy": "pead", "size_usd": 5000.0},
            {"ticker": "BBB", "weight": 0.05, "side": "short", "strategy": "pead", "size_usd": 5000.0},
            {"ticker": "CCC", "weight": 0.05, "side": "long", "strategy": "pead", "size_usd": 5000.0},
        ],
        "pairs_signals": [], "pead_signals": [], "macro_regime": {"regime": "neutral"},
    }
    if selected is not None:
        s["selected_tickers"] = selected
    return s


def test_execute_only_approved_subset(monkeypatch):
    submitted = _patch_execute_deps(monkeypatch)
    out = nodes.execute_node(_state(selected=["AAA", "CCC"]))
    assert sorted(submitted) == ["AAA", "CCC"]  # BBB NOT submitted
    assert out["orders"] and all(o["ticker"] in ("AAA", "CCC") for o in out["orders"])


def test_execute_none_approved_no_orders(monkeypatch):
    submitted = _patch_execute_deps(monkeypatch)
    out = nodes.execute_node(_state(selected=[]))
    assert submitted == []  # broker never called
    assert out == {"orders": [], "execution_report": "No positions approved — no trades."}


def test_execute_full_approval_all_submitted(monkeypatch):
    submitted = _patch_execute_deps(monkeypatch)
    nodes.execute_node(_state(selected=["AAA", "BBB", "CCC"]))
    assert sorted(submitted) == ["AAA", "BBB", "CCC"]


def test_execute_backward_compat_selection_absent_runs_all(monkeypatch):
    # No selected_tickers (old checkpoints / offline pipeline) → execute ALL.
    submitted = _patch_execute_deps(monkeypatch)
    nodes.execute_node(_state(selected=None))
    assert sorted(submitted) == ["AAA", "BBB", "CCC"]


# ── handle_approval_callback: per-position toggles + execute ──────────────────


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


class FakeMsg:
    def __init__(self, text="brief"):
        self.text = text
        self.date = "t"


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.message = FakeMsg()
        self.edits: list[str] = []
        self.answered = False

    async def answer(self):
        self.answered = True

    async def edit_message_text(self, text, reply_markup=None, parse_mode=None):
        self.edits.append(text)


class FakeUpdate:
    def __init__(self, query):
        self.callback_query = query


def _signals():
    return [
        {"ticker": "AAA", "side": "long", "strategy": "pead", "size_usd": 5000.0},
        {"ticker": "BBB", "side": "short", "strategy": "pead", "size_usd": 5000.0},
    ]


def _paused_graph(selected=None):
    values = {"portfolio_signals": _signals(), "briefing": "b", "risk_check": {}, "macro_regime": {}}
    if selected is not None:
        values["selected_tickers"] = selected
    return FakeGraph(FakeSnapshot(values, ("human_gate_node",)))


def test_callback_toggle_persists_selection(monkeypatch):
    import connectors.telegram_connector as tg
    import graph.pipeline as pipeline

    g = _paused_graph()
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)

    asyncio.run(tg.handle_approval_callback(FakeUpdate(FakeQuery("pa:run-x:AAA")), None))
    assert g.updates[-1]["selected_tickers"] == ["AAA"]
    asyncio.run(tg.handle_approval_callback(FakeUpdate(FakeQuery("pa:run-x:BBB")), None))
    assert g.updates[-1]["selected_tickers"] == ["AAA", "BBB"]  # proposal order preserved
    asyncio.run(tg.handle_approval_callback(FakeUpdate(FakeQuery("pr:run-x:AAA")), None))
    assert g.updates[-1]["selected_tickers"] == ["BBB"]
    assert g.streamed is False  # toggles never resume the graph


def test_callback_exec_resumes_with_selected_subset(monkeypatch):
    import connectors.telegram_connector as tg
    import graph.pipeline as pipeline

    g = _paused_graph(selected=["AAA"])
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)

    asyncio.run(tg.handle_approval_callback(FakeUpdate(FakeQuery("exec:run-x")), None))
    assert g.streamed is True  # resumed → reaches execute_node
    last = g.updates[-1]
    assert last["approved"] is True and last["selected_tickers"] == ["AAA"]


def test_callback_cancel_no_resume(monkeypatch):
    import connectors.telegram_connector as tg
    import graph.pipeline as pipeline

    g = _paused_graph(selected=["AAA"])
    monkeypatch.setattr(pipeline, "get_graph", lambda: g)

    asyncio.run(tg.handle_approval_callback(FakeUpdate(FakeQuery("cancel:run-x")), None))
    assert g.streamed is False  # cancel never resumes
    assert g.updates[-1]["approved"] is False
