"""
graph/nodes.py — One function per LangGraph node.

Each node receives the full HedgeFundState, does its work,
and returns a dict with only the keys it changes.
LangGraph merges the partial update into the shared state.

Imports from:
    strategies/  — pure-Python quant logic (no LLM)
    agents/      — LLM wrappers (research, portfolio, compliance)
    connectors/  — broker + Telegram
    risk/        — rule engine
"""

from __future__ import annotations

import logging

from graph.state import HedgeFundState

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 1. RESEARCH NODE  (06:00)
# ─────────────────────────────────────────────────────────────────────────────


def research_node(state: HedgeFundState) -> dict:
    """
    Calls the Research Agent (Qwen 72B / DeepSeek API) to produce a
    plain-English market briefing. No trading decisions here.

    Output keys: briefing
    """
    from agents.research_agent import generate_briefing

    log.info("[research_node] Generating market briefing for %s", state["run_date"])

    briefing = generate_briefing(
        run_date=state["run_date"],
        capital_usd=state["capital_usd"],
    )

    log.info("[research_node] Briefing generated (%d chars)", len(briefing))
    return {"briefing": briefing}


# ─────────────────────────────────────────────────────────────────────────────
# 2. STRATEGIES NODE  (runs after research)
# ─────────────────────────────────────────────────────────────────────────────


def strategies_node(state: HedgeFundState) -> dict:
    """
    Runs all three strategy modules in sequence:
      - Pairs Trading  → pairs_signals
      - PEAD           → pead_signals
      - Macro Regime   → macro_regime (overlay, not a signal list)

    All pure Python — zero LLM calls here.

    Output keys: pairs_signals, pead_signals, macro_regime
    """
    from connectors.market_data import get_market_data_service
    from strategies.macro_regime import run_macro_regime
    from strategies.pairs_trading import run_pairs_strategy
    from strategies.pead_strategy import run_pead_strategy

    log.info("[strategies_node] Running strategy modules")

    # Composition root: build one shared data service and inject it into every
    # strategy so none of them reach for an API client directly.
    market_data = get_market_data_service()

    macro = run_macro_regime(market_data=market_data)
    pairs = run_pairs_strategy(regime=macro["regime"], market_data=market_data)
    pead = run_pead_strategy(regime=macro["regime"], market_data=market_data)

    log.info(
        "[strategies_node] macro=%s | pairs=%d signals | pead=%d signals",
        macro["regime"],
        len(pairs),
        len(pead),
    )

    return {
        "macro_regime": macro,
        "pairs_signals": pairs,
        "pead_signals": pead,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. PORTFOLIO NODE
# ─────────────────────────────────────────────────────────────────────────────


def portfolio_node(state: HedgeFundState) -> dict:
    """
    Sends all signals + macro regime + briefing to the Portfolio Agent
    (DeepSeek R1 671B via cloud API) for position sizing and allocation.

    The LLM returns a list of PortfolioSignal dicts.

    Output keys: portfolio_signals
    """
    from agents.portfolio_agent import build_portfolio

    log.info("[portfolio_node] Calling Portfolio Agent (DeepSeek R1)")

    signals = build_portfolio(
        pairs_signals=state["pairs_signals"],
        pead_signals=state["pead_signals"],
        macro_regime=state["macro_regime"],
        briefing=state["briefing"],
        capital_usd=state["capital_usd"],
    )

    log.info("[portfolio_node] %d position(s) sized", len(signals))
    return {"portfolio_signals": signals}


# ─────────────────────────────────────────────────────────────────────────────
# 4. RISK NODE
# ─────────────────────────────────────────────────────────────────────────────


def risk_node(state: HedgeFundState) -> dict:
    """
    Pure rule engine — no LLM.
    Checks VaR, gross exposure, and per-position limits against hard limits.

    R1 Distill 14B is called ONLY for the human-readable explanation
    if a violation is found — it never decides, it explains.

    Output keys: risk_check
    """
    from risk.config import get_risk_limits
    from risk.explainer import explain_violations  # calls R1 Distill 14B
    from risk.rule_engine import evaluate_risk

    log.info("[risk_node] Evaluating portfolio risk")

    # Covariance VaR needs price history, so always wire the (cached) data
    # service. It gracefully falls back to the fixed-vol estimate if history is
    # insufficient. The correlation check additionally consumes it when enabled.
    limits = get_risk_limits()
    price_provider = None
    try:
        from connectors.market_data import get_market_data_service

        price_provider = get_market_data_service()
    except Exception as e:  # never let a data hiccup block the risk gate
        log.warning(
            "[risk_node] market-data service unavailable (%s) — VaR will use fixed-vol fallback", e
        )

    check = evaluate_risk(
        portfolio_signals=state["portfolio_signals"],
        capital_usd=state["capital_usd"],
        macro_regime=state["macro_regime"],
        price_provider=price_provider,
        limits=limits,
    )

    if not check["passed"] and check["violations"]:
        log.warning("[risk_node] Risk violations: %s", check["violations"])
        # Append LLM explanation to violations list for the Telegram message
        explanation = explain_violations(check["violations"], state["portfolio_signals"])
        check["violations"].append(f"[AI explanation] {explanation}")

    log.info("[risk_node] Risk check passed=%s | VaR=$%.0f", check["passed"], check["var_95"])
    return {"risk_check": check}


# ─────────────────────────────────────────────────────────────────────────────
# 5. HUMAN GATE NODE  (INTERRUPT — pipeline pauses here)
# ─────────────────────────────────────────────────────────────────────────────


def human_gate_node(state: HedgeFundState) -> dict:
    """
    LangGraph interrupts BEFORE this node (see pipeline.py: interrupt_before).

    Flow:
      1. Graph pauses → APScheduler sends Telegram message with summary + ✅/❌
      2. Trader taps button → Telegram bot calls graph.update_state(approved=True/False)
      3. graph.invoke() is called again with the same thread_id → resumes here
      4. This node just reads state["approved"] and returns (routing is in pipeline.py)

    The Telegram message is sent by the scheduler, not this node.
    This node is intentionally minimal — it just validates the approval field.

    Output keys: approved (already set by bot), approval_note
    """
    approved = state.get("approved")
    note = state.get("approval_note", "")

    if approved is None:
        # Should not happen in normal flow — scheduler guards this
        log.error("[human_gate_node] Reached without approval decision — aborting")
        return {"approved": False, "approval_note": "No decision received (timeout)"}

    log.info("[human_gate_node] Decision: %s | Note: %s", approved, note)
    return {"approved": approved, "approval_note": note}


# ─────────────────────────────────────────────────────────────────────────────
# 6. EXECUTE NODE
# ─────────────────────────────────────────────────────────────────────────────


def _approved_signals(state: HedgeFundState) -> list:
    """The subset of portfolio_signals the trader approved for execution.

    `selected_tickers` absent/None → ALL signals (backward-compatible with the old
    all-or-nothing approval and the offline pipeline). Present (even empty) → only those
    tickers. Selection lives in state so a future UI drives the same per-position filter.
    """
    signals = state.get("portfolio_signals") or []
    selected = state.get("selected_tickers")
    if selected is None:
        return list(signals)
    chosen = set(selected)
    return [s for s in signals if s.get("ticker") in chosen]


def execute_node(state: HedgeFundState) -> dict:
    """
    Converts PortfolioSignals into broker orders and submits to Alpaca.

    Steps:
      1. Compliance Agent (Qwen 72B) does final pre-trade check
      2. Convert signals → Order dicts
      3. Submit to Alpaca (paper or live depending on env)
      4. Send fill report via Telegram

    Output keys: orders, execution_report
    """
    from control.switch import is_active

    # ── Global kill switch: stand down (no broker call, no orders) while halted ─
    # Only blocks NEW orders; existing positions/orders are untouched.
    if not is_active():
        log.warning("[execute_node] Kill switch active — halted; no orders submitted.")
        return {"orders": [], "execution_report": "Halted — no orders submitted."}

    # ── Per-position approval: execute only the approved subset ───────────────
    approved_signals = _approved_signals(state)
    if not approved_signals:
        log.info("[execute_node] No positions approved — no trades.")
        return {"orders": [], "execution_report": "No positions approved — no trades."}

    from agents.compliance_agent import pre_trade_check
    from connectors.brokers import get_broker
    from connectors.telegram_connector import send_execution_report_sync

    log.info("[execute_node] Starting order execution")

    # ── Compliance check ──────────────────────────────────────────────────────
    compliance_ok, compliance_note = pre_trade_check(
        portfolio_signals=approved_signals,
        briefing=state["briefing"],
    )

    if not compliance_ok:
        log.warning("[execute_node] Compliance blocked execution: %s", compliance_note)
        return {
            "orders": [],
            "execution_report": f"BLOCKED by compliance: {compliance_note}",
        }

    # ── Build orders ──────────────────────────────────────────────────────────
    from connectors.order_builder import drop_held_orders, signals_to_orders

    orders = signals_to_orders(approved_signals)

    # ── Anti-stacking: don't re-open names/pairs already held at the broker ────
    broker = get_broker()
    orders = drop_held_orders(orders, broker)

    # ── Submit via the configured broker (BROKER env; default alpaca) ─────────
    fills = broker.submit_orders(orders)

    # ── Trade journal (best-effort; a journal failure must NEVER block trading) ─
    # Idempotent on client_order_id, so re-running this node on a graph resume
    # does not double-record.
    try:
        from analytics.trade_journal import get_journal

        journal = get_journal()
        regime = state.get("macro_regime", {}).get("regime")
        for o, f in zip(orders, fills):
            journal.record(o, f, run_date=state.get("run_date"), regime=regime)
    except Exception as e:
        log.warning("[execute_node] trade journal record failed (non-fatal): %s", e)

    # ── ML capture (Phase 0): leak-free decision-time feature snapshot ─────────
    # Best-effort + idempotent — a capture failure must NEVER block trading.
    try:
        from datetime import datetime, timezone

        from analytics.trade_journal import build_observations, get_journal

        observations = build_observations(
            approved_signals,  # capture only what was actually traded (approved subset)
            state.get("pairs_signals") or [],
            state.get("pead_signals") or [],
            state.get("macro_regime") or {},
            run_date=state.get("run_date"),
            opened_at=datetime.now(timezone.utc).isoformat(),
        )
        # ── Shadow scoring (Phase 2): attach each signal's P(win) at decision
        # time from a deployed model card. SHADOW ONLY — it changes nothing about
        # sizing or the orders already submitted; it just records what the model
        # would have said, for later evaluation. Pure-numpy, no scikit-learn.
        try:
            from config.settings import get_settings

            if get_settings().ml_shadow_enabled:
                from ml.scorer import get_scorers

                scorers = get_scorers()
                for obs in observations:
                    obs["meta_score"] = scorers.score(
                        obs.get("strategy"), obs.get("features") or {}
                    )
        except Exception as e:
            log.warning("[execute_node] meta shadow-scoring failed (non-fatal): %s", e)

        journal = get_journal()
        for obs in observations:
            journal.record_observation(obs)
    except Exception as e:
        log.warning("[execute_node] ML observation capture failed (non-fatal): %s", e)

    report = _build_report(orders, fills, state)
    send_execution_report_sync(report)

    log.info("[execute_node] Submitted %d orders | %s", len(orders), report[:120])
    return {"orders": orders, "execution_report": report}


def _build_report(orders, fills, state: HedgeFundState) -> str:
    lines = [
        f"📊 **Execution Report** — {state['run_date']}",
        f"Capital: ${state['capital_usd']:,.0f}",
        f"Regime: {state['macro_regime']['regime']}",
        "",
        "**Orders:**",
    ]
    for o, f in zip(orders, fills):
        status = "✅ filled" if f.get("filled") else "⚠️ " + f.get("error", "unknown")
        lines.append(
            f"  {o['side'].upper()} {o['qty']} {o['ticker']} [{o['strategy_tag']}] — {status}"
        )
    return "\n".join(lines)
