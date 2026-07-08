"""
test_pipeline_offline.py — full pipeline run with NO network and NO API keys.

Runs the REAL graph (research -> strategies -> portfolio -> risk ->
human_gate [interrupt] -> execute) end to end using an in-memory checkpointer.
Only the external IO leaves (LLM calls, FRED/Polygon/EODHD HTTP, Alpaca, Telegram)
are monkeypatched, so this is a deterministic smoke test of the wiring,
routing, the human-gate interrupt/resume, and — importantly — that the state
stays serializable (no numpy.float64 leaking into the checkpoint).

Run:
    python test_pipeline_offline.py

Exit code 0 = pipeline ran beginning to end and produced orders.
"""

import json
import os
import tempfile
from datetime import date

# Isolate the trade journal to a throwaway DB so the offline run never writes to
# the repo's analytics/trades.db (execute_node records every order).
os.environ.setdefault("ANALYTICS_DB_PATH", os.path.join(tempfile.mkdtemp(), "offline_trades.db"))

import numpy as np
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph

import agents.compliance_agent as compliance
import agents.portfolio_agent as portfolio
import agents.research_agent as research
import connectors.alpaca_connector as alpaca
import connectors.market_data as market_data
import connectors.order_builder as order_builder
import connectors.telegram_connector as telegram
import risk.explainer as explainer
import strategies.pairs_trading as pairs
import strategies.pead_strategy as pead
from graph import nodes
from graph.pipeline import approval_router, risk_router
from graph.state import HedgeFundState


# ── Fake market-data service (the new DI seam) ───────────────────────────────
# The whole data layer is now swappable via MarketDataService, so the offline
# test injects ONE fake instead of patching per-strategy internals.
class FakeMarketDataService:
    def get_closes(self, ticker, lookback_days=60):
        # Controlled, DETERMINISTIC closes so the covariance VaR / drawdown that
        # now consume them are stable run-to-run. Only the GS/MS pair diverges
        # enough to trade (large spread z-score); every other candidate pair is
        # an identical ramp → zero-variance spread → no signal. This yields the
        # intended offline book: one pair (GS/MS) + one PEAD name, no conflicts.
        ramp = np.linspace(100, 110, lookback_days)
        if ticker in ("GS", "MS"):
            series = ramp * 2.0
            if ticker == "GS":
                series = series + 1.0  # cointegrated with MS (constant spread)
                series[-1] += 12.0  # recent divergence → tradable z-score
            return list(series)
        return list(ramp)

    def get_news(self, ticker, limit=10):
        return []

    def get_recent_earnings(self, lookback_days):
        return [
            {
                "ticker": "NVDA",
                "actual_eps": 1.2,
                "consensus_eps": 1.0,
                "revenue_actual": 26.0e9,
                "revenue_estimate": 24.5e9,
                "report_date": "2026-06-28",
                "transcript_snippet": "",
            }
        ]

    def get_fundamentals(self, ticker):
        # Large-cap, profitable — passes PEAD's fundamental filters.
        return {"market_cap": 2.5e12, "profit_margin": 0.55, "pe_ratio": 60.0}

    def get_fred_latest(self, series_id, fallback=0.0):
        # CFNAIMA3 > 0 → above-trend growth (risk_on vote); see macro_regime.py
        return {"VIXCLS": 15.0, "T10Y2Y": 0.4, "CFNAIMA3": 0.3}.get(series_id, fallback)


# Inject the fake everywhere strategies pull the shared service.
market_data.get_market_data_service = lambda: FakeMarketDataService()


# ── Stub the remaining external IO leaves (LLMs, FinBERT, broker, telegram) ──
research.chat = lambda **k: "Markets steady overnight. Risk sentiment neutral-positive."
portfolio.chat = lambda **k: json.dumps(
    {
        "positions": [
            {"ticker": "GS", "weight": 0.05, "side": "long", "strategy": "pairs", "size_usd": 5000},
            {
                "ticker": "NVDA",
                "weight": 0.04,
                "side": "short",
                "strategy": "pead",
                "size_usd": 4000,
            },
        ],
        "rationale": "diversified",
    }
)
compliance.chat = lambda **k: "OK"
explainer.chat = lambda **k: "explained"

pairs._is_cointegrated = lambda a, b, p_threshold=0.05: True  # deterministic (no statsmodels call)
order_builder.get_last_price = lambda t: 150.0  # broker (Alpaca) — out of data-layer scope
alpaca.submit_orders = lambda orders: [
    {"ticker": o["ticker"], "filled": True, "order_id": "sim", "error": None} for o in orders
]
telegram.send_execution_report_sync = lambda r: print("   [telegram stub]", r.splitlines()[0])


# ── Serde-safety guard (mirrors the checkpointer's constraints) ──────────────
def assert_serde_safe(obj, path="state"):
    if isinstance(obj, np.ndarray):
        return
    if isinstance(obj, np.generic):
        raise AssertionError(f"numpy scalar leaked into state at {path}: {type(obj).__name__}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert_serde_safe(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            assert_serde_safe(v, f"{path}[{i}]")


# ── Build the graph (same topology as graph/pipeline.py) ─────────────────────
def human_gate(state):
    return {"approved": state.get("approved"), "approval_note": state.get("approval_note", "")}


def test_offline_pipeline():
    # This test exercises the DAILY pead/pairs book; select it explicitly (the live
    # default is now the GP quality shadow-test). run_kind is unset → "daily".
    from config.settings import get_settings

    get_settings().live_strategies = ["pead", "pairs"]
    pead._get_sentiment = lambda t, txt, md=None: 0.3  # no network (LLM/FinBERT) in offline run
    b = StateGraph(HedgeFundState)
    b.add_node("research_node", nodes.research_node)
    b.add_node("strategies_node", nodes.strategies_node)
    b.add_node("portfolio_node", nodes.portfolio_node)
    b.add_node("risk_node", nodes.risk_node)
    b.add_node("human_gate_node", human_gate)
    b.add_node("execute_node", nodes.execute_node)
    b.set_entry_point("research_node")
    b.add_edge("research_node", "strategies_node")
    b.add_edge("strategies_node", "portfolio_node")
    b.add_edge("portfolio_node", "risk_node")
    b.add_conditional_edges(
        "risk_node", risk_router, {"human_gate_node": "human_gate_node", "abort": END}
    )
    b.add_conditional_edges(
        "human_gate_node", approval_router, {"execute_node": "execute_node", "abort": END}
    )
    b.add_edge("execute_node", END)
    graph = b.compile(checkpointer=InMemorySaver(), interrupt_before=["human_gate_node"])

    cfg = {"configurable": {"thread_id": "offline-test"}}
    init = {
        "run_date": date.today().isoformat(),
        "capital_usd": 100000.0,
        "briefing": "",
        "pairs_signals": [],
        "pead_signals": [],
        "macro_regime": {},
        "portfolio_signals": [],
        "risk_check": {},
        "approved": None,
        "approval_note": "",
        "orders": [],
        "execution_report": "",
    }

    print(">>> Running pipeline to human gate ...")
    for event in graph.stream(init, config=cfg):
        print("    completed:", list(event.keys())[0])

    state = graph.get_state(cfg).values
    assert_serde_safe(state)
    print(
        "    regime:",
        state["macro_regime"]["regime"],
        "| positions:",
        len(state["portfolio_signals"]),
        "| risk passed:",
        state["risk_check"]["passed"],
    )

    print(">>> Approving and resuming ...")
    graph.update_state(cfg, {"approved": True, "approval_note": "offline approve"})
    for event in graph.stream(None, config=cfg):
        print("    completed:", list(event.keys())[0])

    final = graph.get_state(cfg).values
    assert_serde_safe(final)
    assert final.get("orders"), "no orders produced"
    print(
        ">>> Orders:", len(final["orders"]), "| report:", final["execution_report"].splitlines()[0]
    )
    print("\nPASS: pipeline ran beginning to end; state is checkpoint-serializable.")


if __name__ == "__main__":
    test_offline_pipeline()
