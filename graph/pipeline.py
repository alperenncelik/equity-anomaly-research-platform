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

from langgraph.checkpoint.redis import AsyncRedisSaver
from langgraph.graph import END, StateGraph

from graph.nodes import (
    execute_node,
    human_gate_node,
    portfolio_node,
    research_node,
    risk_node,
    strategies_node,
)
from graph.state import HedgeFundState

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

    # ── Async Redis checkpointer (crash recovery) ─────────────────────────────
    # The whole app runs on asyncio (scheduler + Telegram bot), and the graph is
    # driven with `astream` / `aget_state` / `aupdate_state`, so the checkpointer
    # MUST be the async saver — the sync RedisSaver does not implement the async
    # checkpoint methods. Index creation (asetup) is async and is performed once
    # at startup via asetup_checkpointer(), inside the running event loop.
    checkpointer = AsyncRedisSaver(redis_url=redis_url)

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


async def asetup_checkpointer() -> None:
    """Create the Redis search indexes the async checkpointer needs.

    Must be awaited once at startup, inside the running event loop, before the
    graph is first streamed. Idempotent; logged (not raised) if Redis is briefly
    unreachable so the process can still come up and retry on first write.
    """
    checkpointer = getattr(get_graph(), "checkpointer", None)
    if checkpointer is None or not hasattr(checkpointer, "asetup"):
        return
    try:
        await checkpointer.asetup()
        logging.getLogger(__name__).info("[pipeline] Redis checkpointer indexes ready")
    except Exception as e:  # noqa: BLE001 — surfaced, not fatal at boot
        logging.getLogger(__name__).warning(
            "[pipeline] AsyncRedisSaver.asetup() deferred (Redis not reachable?): %s", e
        )
