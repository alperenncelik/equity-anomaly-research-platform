"""
graph/pipeline.py — LangGraph graph definition.

Topology:
    research_node → strategies_node → portfolio_node → risk_node
    → human_gate_node [INTERRUPT] → execute_node

Run with:
    from graph.pipeline import build_graph
    graph = build_graph()
    result = graph.invoke(initial_state)
"""

from __future__ import annotations

import logging

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.redis import RedisSaver

from graph.state import HedgeFundState
from graph.nodes import (
    research_node,
    strategies_node,
    portfolio_node,
    risk_node,
    human_gate_node,
    execute_node,
)


# ── Conditional edge: did risk pass? ─────────────────────────────────────────

def risk_router(state: HedgeFundState) -> str:
    """Route to human_gate only if risk check passed, else abort."""
    if state["risk_check"]["passed"]:
        return "human_gate_node"
    return "abort"


def approval_router(state: HedgeFundState) -> str:
    """After human gate resolves: execute or abort."""
    if state.get("approved") is True:
        return "execute_node"
    return "abort"


# ── Graph builder ─────────────────────────────────────────────────────────────

def build_graph(redis_url: str = "redis://localhost:6379") -> StateGraph:
    """
    Build and compile the LangGraph pipeline.

    Args:
        redis_url: Redis connection string for checkpoint persistence.
                   If the graph crashes, it resumes from the last checkpoint.

    Returns:
        Compiled graph ready for .invoke() or .stream()
    """
    builder = StateGraph(HedgeFundState)

    # ── Register nodes ────────────────────────────────────────────────────────
    builder.add_node("research_node",    research_node)
    builder.add_node("strategies_node",  strategies_node)
    builder.add_node("portfolio_node",   portfolio_node)
    builder.add_node("risk_node",        risk_node)
    builder.add_node("human_gate_node",  human_gate_node)
    builder.add_node("execute_node",     execute_node)

    # ── Entry point ───────────────────────────────────────────────────────────
    builder.set_entry_point("research_node")

    # ── Linear edges ─────────────────────────────────────────────────────────
    builder.add_edge("research_node",   "strategies_node")
    builder.add_edge("strategies_node", "portfolio_node")
    builder.add_edge("portfolio_node",  "risk_node")

    # ── Conditional: risk gate ────────────────────────────────────────────────
    builder.add_conditional_edges(
        "risk_node",
        risk_router,
        {
            "human_gate_node": "human_gate_node",
            "abort": END,
        },
    )

    # ── Conditional: approval gate ────────────────────────────────────────────
    builder.add_conditional_edges(
        "human_gate_node",
        approval_router,
        {
            "execute_node": "execute_node",
            "abort": END,
        },
    )

    builder.add_edge("execute_node", END)

    # ── Redis checkpointer (crash recovery) ───────────────────────────────────
    # RedisSaver.from_conn_string() returns a context manager; for a long-lived
    # singleton we construct directly and call setup() to create indexes.
    checkpointer = RedisSaver(redis_url=redis_url)
    try:
        checkpointer.setup()  # idempotent — creates Redis search indexes if missing
    except Exception as e:
        # If Redis isn't reachable yet at build time, defer — first checkpoint
        # write will surface the error. Logged so it isn't silent.
        logging.getLogger(__name__).warning(
            "[pipeline] RedisSaver.setup() deferred (Redis not reachable?): %s", e
        )

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=["human_gate_node"],  # pipeline pauses here for approval
    )


# ── Shared singleton ──────────────────────────────────────────────────────────
# Built once on import. Both scheduler.py and telegram_connector.py import this
# same instance so they operate on the same checkpoints.

import os as _os

GRAPH = None


def get_graph():
    """Return the shared compiled graph, building it on first use."""
    global GRAPH
    if GRAPH is None:
        GRAPH = build_graph(redis_url=_os.getenv("REDIS_URL", "redis://localhost:6379"))
    return GRAPH
