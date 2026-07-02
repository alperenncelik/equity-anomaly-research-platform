"""
risk/live_monitor.py

Live risk monitor — runs independently of the LangGraph pipeline.

Called every 60s during market hours by scheduler.live_risk_loop().
Pulls current positions from Alpaca, recomputes intraday risk, and if any
HARD limit is breached, cancels all open orders, optionally liquidates,
and alerts via Telegram.

The decision is rule-based. R1 Distill 14B is only used to explain the breach
in the alert message — it never triggers the action.
"""

from __future__ import annotations

import logging

from connectors.brokers import get_broker
from control.channel import get_control_channel
from risk.config import get_risk_limits

log = logging.getLogger(__name__)

# Intraday hard limits now live in risk.config.RiskLimits (env-driven; defaults
# are the previous 3% intraday / 8% per-position / no-liquidate values).

# Session-start equity, set on first call of the day
_session_start_equity: float | None = None


async def run_live_risk_check() -> None:
    """
    One iteration of the live risk check. Safe to call every 60s.
    """
    global _session_start_equity
    limits = get_risk_limits()
    broker = get_broker()

    equity = broker.get_account_equity()
    if _session_start_equity is None:
        _session_start_equity = equity
        log.info("[live_risk] Session start equity set: $%s", f"{equity:,.0f}")

    # ── Portfolio-level drawdown check ────────────────────────────────────────
    drawdown = (_session_start_equity - equity) / _session_start_equity
    if drawdown >= limits.intraday_loss_limit:
        await _handle_portfolio_breach(drawdown, equity)
        return  # already acted; skip per-position checks this cycle

    # ── Per-position stop-loss check ──────────────────────────────────────────
    positions = broker.get_positions()
    for p in positions:
        try:
            unrealized_pct = float(p.unrealized_plpc)  # Alpaca gives this as a fraction
        except (AttributeError, ValueError):
            continue

        if unrealized_pct <= -limits.single_position_stop:
            await _handle_position_stop(p, unrealized_pct)


# ── Breach handlers ───────────────────────────────────────────────────────────


async def _handle_portfolio_breach(drawdown: float, equity: float) -> None:
    """Portfolio-level hard limit hit — cancel all orders, alert, optional flatten."""
    limits = get_risk_limits()
    broker = get_broker()
    cancelled = broker.cancel_all_orders()
    msg = (
        f"🚨 **HARD LIMIT BREACH** 🚨\n"
        f"Intraday drawdown {drawdown:.2%} ≥ {limits.intraday_loss_limit:.0%}\n"
        f"Equity: ${equity:,.0f}\n"
        f"Cancelled {cancelled} open order(s)."
    )

    if limits.liquidate_on_breach:
        closed = broker.liquidate_all()
        msg += f"\nLiquidated {closed} position(s)."
    else:
        msg += "\nPositions left open — manual review required."

    log.error("[live_risk] %s", msg.replace("\n", " "))
    await get_control_channel().notify(msg)


async def _handle_position_stop(position, unrealized_pct: float) -> None:
    """Single-position stop-loss hit — close that position and alert."""
    broker = get_broker()
    symbol = position.symbol
    try:
        broker.close_position(symbol)
        broker.cancel_all_orders()  # cancel any resting orders on the name
        msg = (
            f"🛑 **STOP-LOSS** {symbol}\n"
            f"Unrealised {unrealized_pct:.2%} ≤ -{get_risk_limits().single_position_stop:.0%}\n"
            f"Position closed at market."
        )
        log.warning("[live_risk] %s", msg.replace("\n", " "))
        await get_control_channel().notify(msg)
    except Exception as e:
        log.error("[live_risk] Failed to close %s on stop: %s", symbol, e)
        await get_control_channel().notify(
            f"⚠️ Stop-loss on {symbol} triggered but close FAILED: {e}"
        )


def reset_session() -> None:
    """Call at market open to reset the session-start equity baseline."""
    global _session_start_equity
    _session_start_equity = None
    log.info("[live_risk] Session baseline reset")
