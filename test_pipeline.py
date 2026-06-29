import os
import asyncio
from datetime import date
from dotenv import load_dotenv

load_dotenv()

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import InMemorySaver
from graph.state import HedgeFundState
from graph.nodes import (
    research_node, strategies_node, portfolio_node, risk_node, execute_node,
)
from graph.pipeline import risk_router, approval_router
from connectors.alpaca_connector import get_account_equity

def human_gate(state):
    return {"approved": state.get("approved"), "approval_note": state.get("approval_note", "")}

# Redis yerine bellek-ici checkpoint (sadece test icin)
b = StateGraph(HedgeFundState)
b.add_node("research_node", research_node)
b.add_node("strategies_node", strategies_node)
b.add_node("portfolio_node", portfolio_node)
b.add_node("risk_node", risk_node)
b.add_node("human_gate_node", human_gate)
b.add_node("execute_node", execute_node)
b.set_entry_point("research_node")
b.add_edge("research_node", "strategies_node")
b.add_edge("strategies_node", "portfolio_node")
b.add_edge("portfolio_node", "risk_node")
b.add_conditional_edges("risk_node", risk_router,
                        {"human_gate_node": "human_gate_node", "abort": END})
b.add_conditional_edges("human_gate_node", approval_router,
                        {"execute_node": "execute_node", "abort": END})
b.add_edge("execute_node", END)
graph = b.compile(checkpointer=InMemorySaver(), interrupt_before=["human_gate_node"])

cfg = {"configurable": {"thread_id": "manual-test"}}

print(">>> Hesap bakiyesi cekiliyor...")
equity = get_account_equity()
print(f">>> Equity: ${equity:,.0f}\n")

init = {
    "run_date": date.today().isoformat(), "capital_usd": equity,
    "briefing": "", "pairs_signals": [], "pead_signals": [],
    "macro_regime": {}, "portfolio_signals": [],
    "risk_check": {}, "approved": None, "approval_note": "",
    "orders": [], "execution_report": "",
}

print(">>> Pipeline calisiyor (research -> strateji -> portfoy -> risk)...\n")
for event in graph.stream(init, config=cfg):
    node = list(event.keys())[0]
    print(f"    tamamlandi: {node}")

state = graph.get_state(cfg).values
print("\n" + "="*50)
print("MAKRO REJIM:", state.get("macro_regime", {}).get("regime", "?"))
print("PAIRS sinyal:", len(state.get("pairs_signals", [])))
print("PEAD sinyal:", len(state.get("pead_signals", [])))
print("PORTFOY pozisyon:", len(state.get("portfolio_signals", [])))
print("RISK gecti mi:", state.get("risk_check", {}).get("passed"))
print("="*50)
print("\n>>> Pipeline insan kapisinda durdu. Telegram'a brifing gonderiliyor...")

async def send_brief():
    from connectors.telegram_connector import send_briefing_with_approval
    await send_briefing_with_approval(
        briefing=state.get("briefing", ""),
        risk_check=state.get("risk_check", {}),
        portfolio_signals=state.get("portfolio_signals", []),
        macro_regime=state.get("macro_regime", {}),
        thread_id="manual-test",
    )
    print(">>> Telefonuna bak! Brifing + onay butonu gitti.")

asyncio.run(send_brief())
