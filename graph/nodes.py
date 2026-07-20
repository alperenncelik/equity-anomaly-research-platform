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

from config.settings import get_settings
from graph.state import HedgeFundState

log = logging.getLogger(__name__)


def _is_gp_rebalance(state: HedgeFundState) -> bool:
    """True when this run is the monthly GP rebalance AND gp is a selected strategy."""
    return state.get("run_kind") == "gp_rebalance" and "gp" in set(get_settings().live_strategies)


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
    Runs the SELECTED strategy set (config.live_strategies), all pure Python:
      - "daily" run  → pairs_signals / pead_signals (whichever are selected)
      - "gp_rebalance" run → gp_signals (the frozen GP quality book, monthly)
    Macro regime is always computed as an overlay.

    Which set runs is config-gated (live_strategies) AND cadence-gated (run_kind),
    so the GP monthly book and the pead/pairs daily book never trade on the same
    run. PEAD/pairs are preserved, just gated off when GP is active.

    Output keys: macro_regime, pairs_signals, pead_signals, gp_signals
    """
    from connectors.market_data import get_market_data_service
    from strategies.macro_regime import run_macro_regime

    live = set(get_settings().live_strategies)
    run_kind = state.get("run_kind") or "daily"
    log.info("[strategies_node] run_kind=%s | live_strategies=%s", run_kind, sorted(live))

    # Composition root: one shared data service injected into every strategy.
    market_data = get_market_data_service()
    macro = run_macro_regime(market_data=market_data)

    pairs: list = []
    pead: list = []
    gp: list = []
    if run_kind == "gp_rebalance":
        if "gp" in live:
            from strategies.gp_live import build_gp_signals

            gp = build_gp_signals(market_data, state["capital_usd"], state["run_date"])
    else:  # daily
        if "pairs" in live:
            from strategies.pairs_trading import run_pairs_strategy

            pairs = run_pairs_strategy(regime=macro["regime"], market_data=market_data)
        if "pead" in live:
            from strategies.pead_strategy import run_pead_strategy

            pead = run_pead_strategy(regime=macro["regime"], market_data=market_data)

    log.info(
        "[strategies_node] macro=%s | pairs=%d | pead=%d | gp=%d",
        macro["regime"],
        len(pairs),
        len(pead),
        len(gp),
    )
    return {
        "macro_regime": macro,
        "pairs_signals": pairs,
        "pead_signals": pead,
        "gp_signals": gp,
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
    # ── GP rebalance: the basket is already sized (dollar-neutral quintiles),
    #    so pass it through unchanged — the LLM sizer is for pead/pairs only. ──
    if _is_gp_rebalance(state):
        gp = list(state.get("gp_signals") or [])
        log.info(
            "[portfolio_node] GP rebalance — passing %d pre-sized GP signal(s) through", len(gp)
        )
        return {"portfolio_signals": gp}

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
    from risk.explainer import explain_violations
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
    from control.channel import send_report_sync

    log.info("[execute_node] Starting order execution")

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

    broker = get_broker()

    # ── Execution mode (step B): only submission timing + order type change. Timing is handled by
    #    the approval callback / deferred scheduler job (this node just submits when resumed); here
    #    we only set the order TYPE. market_on_open/midday -> DAY market (unchanged); market_on_close
    #    -> tag orders 'cls' (MOC). Resolution FAILS LOUD on an unknown mode. ─
    from datetime import datetime, timezone

    from execution.mode import MODE_MARKET_ON_CLOSE, order_time_in_force, resolve_execution_mode

    exec_mode = resolve_execution_mode(get_settings().execution_mode)
    submission_ts = datetime.now(timezone.utc).isoformat()

    def _apply_tif(orders):
        # BYTE-EQUIVALENT for market_on_open/midday: no time_in_force key added (connector -> DAY).
        if exec_mode == MODE_MARKET_ON_CLOSE:
            for o in orders:
                o["time_in_force"] = order_time_in_force(exec_mode)  # "cls"
        return orders

    # ── GP monthly rebalance: diff the target basket against current positions;
    #    DRY-RUN (default) reports the intended basket + orders and places NOTHING. ─
    if _is_gp_rebalance(state):
        from connectors.order_builder import rebalance_orders

        orders = _apply_tif(rebalance_orders(approved_signals, broker))
        dry_run = bool(get_settings().gp_dry_run)
        report = _gp_basket_report(approved_signals, orders, dry_run)
        if dry_run:
            log.warning(
                "[execute_node] GP DRY-RUN — %d intended order(s); placing NONE", len(orders)
            )
            send_report_sync(report)
            return {"orders": [], "execution_report": report}
        fills = broker.submit_orders(orders)
    else:
        from connectors.order_builder import drop_held_orders, signals_to_orders

        orders = signals_to_orders(approved_signals)
        # ── Anti-stacking: don't re-open names/pairs already held at the broker ──
        orders = _apply_tif(drop_held_orders(orders, broker))
        # ── Submit via the configured broker (BROKER env; default alpaca) ───────
        fills = broker.submit_orders(orders)

    # ── Trade journal (best-effort; a journal failure must NEVER block trading) ─
    # Idempotent on client_order_id, so re-running this node on a graph resume
    # does not double-record.
    try:
        from analytics.trade_journal import get_journal

        journal = get_journal()
        regime = state.get("macro_regime", {}).get("regime")
        for o, f in zip(orders, fills):
            journal.record(
                o, f, run_date=state.get("run_date"), regime=regime,
                execution_mode=exec_mode, submission_ts=submission_ts,
            )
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
    send_report_sync(report)

    log.info("[execute_node] Submitted %d orders | %s", len(orders), report[:120])
    return {"orders": orders, "execution_report": report}


def _gp_basket_report(signals: list, orders: list, dry_run: bool) -> str:
    """Human-readable GP basket + intended orders (for the dry-run Telegram review
    and the live confirmation). Reports the sizing sanity checks the operator wants
    to eyeball: leg counts, gross/net, and the target-vs-position order diff."""
    longs = [s for s in signals if s.get("side") == "long"]
    shorts = [s for s in signals if s.get("side") == "short"]
    gross = sum(abs(float(s.get("size_usd", 0.0))) for s in signals)
    net = sum(
        float(s.get("size_usd", 0.0)) * (1 if s.get("side") == "long" else -1) for s in signals
    )
    head = "🧪 **GP DRY-RUN** (no orders placed)" if dry_run else "📊 **GP Rebalance**"
    lines = [
        head,
        f"Basket: {len(longs)} long / {len(shorts)} short | "
        f"gross ${gross:,.0f} | net ${net:,.0f} (dollar-neutral ~ 0)",
        f"Intended orders (target vs current positions): {len(orders)}",
        "",
        "**Orders:**",
    ]
    for o in orders[:60]:
        lines.append(f"  {o['side'].upper()} {o['qty']} {o['ticker']} [{o['strategy_tag']}]")
    if len(orders) > 60:
        lines.append(f"  … and {len(orders) - 60} more")
    if dry_run:
        lines += ["", "DRY-RUN: set GP_DRY_RUN=false to place these as paper orders."]
    return "\n".join(lines)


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
