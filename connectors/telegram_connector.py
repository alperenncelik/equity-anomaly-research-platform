"""
connectors/telegram_connector.py

Two responsibilities:
  1. SEND — briefings, risk alerts, execution reports
  2. RECEIVE — ✅/❌ approval buttons → graph.update_state + resume

Uses python-telegram-bot v20 (async).
Bot token: TELEGRAM_BOT_TOKEN env var
Chat ID:   TELEGRAM_CHAT_ID env var (your personal chat with the bot)
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import TYPE_CHECKING

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes

if TYPE_CHECKING:
    from graph.state import MacroRegime, PortfolioSignal, RiskCheck

log = logging.getLogger(__name__)


def _parse_chat_id(raw: str | None) -> int:
    """
    Parse TELEGRAM_CHAT_ID into an int defensively.

    Tolerates surrounding whitespace and a stray inline comment (e.g. a value
    like "630400123  # @userinfobot") that python-dotenv may not have stripped,
    so a malformed .env line can never crash module import.
    """
    if not raw:
        return 0
    token = raw.strip().split("#", 1)[0].strip()
    try:
        return int(token)
    except (TypeError, ValueError):
        log.error("[telegram] Invalid TELEGRAM_CHAT_ID %r — notifications disabled", raw)
        return 0


BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN", "") or "").strip()
CHAT_ID   = _parse_chat_id(os.getenv("TELEGRAM_CHAT_ID"))

_bot = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
if not BOT_TOKEN:
    log.warning("[telegram] TELEGRAM_BOT_TOKEN not set — messages will be logged, not sent")
elif not CHAT_ID:
    log.warning("[telegram] TELEGRAM_CHAT_ID not set/invalid — messages cannot be delivered")


# ── Send helpers ──────────────────────────────────────────────────────────────

async def send_message(text: str) -> None:
    if not _bot:
        log.warning("[telegram] No bot token — would have sent: %s", text[:80])
        return
    await _bot.send_message(chat_id=CHAT_ID, text=text, parse_mode=None)


async def send_briefing_with_approval(
    briefing: str,
    risk_check: "RiskCheck",
    portfolio_signals: list["PortfolioSignal"],
    macro_regime: "MacroRegime",
    thread_id: str,
) -> None:
    """
    Send the morning briefing + portfolio plan + risk summary with ✅/❌ buttons.
    Callback data encodes the thread_id so the bot knows which graph to resume.
    """
    # ── Build message ─────────────────────────────────────────────────────────
    regime_emoji = {"risk_on": "🟢", "neutral": "🟡", "risk_off": "🔴"}
    r = macro_regime
    lines = [
        f"📋 **Morning Brief — {thread_id}**",
        "",
        f"Regime: {regime_emoji.get(r.get('regime',''), '⚪')} {r.get('regime','?').upper()}",
        f"VIX: {r.get('vix', 0):.1f} | 10Y-2Y: {r.get('yield_curve_spread', 0):.2f}%",
        "",
        "**Proposed Positions:**",
    ]
    for sig in portfolio_signals:
        direction = "⬆️" if sig["side"] == "long" else "⬇️"
        lines.append(f"  {direction} {sig['ticker']} ${sig['size_usd']:,.0f} [{sig['strategy']}]")

    lines += [
        "",
        f"**Risk:** VaR ${risk_check.get('var_95', 0):,.0f} | "
        f"Gross ${risk_check.get('gross_exposure', 0):,.0f}",
        "",
        "**Briefing Summary:**",
        briefing[:600] + ("…" if len(briefing) > 600 else ""),
    ]

    text = "\n".join(lines)

    # ── Approval keyboard ─────────────────────────────────────────────────────
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Approve", callback_data=f"approve:{thread_id}"),
            InlineKeyboardButton("❌ Reject",  callback_data=f"reject:{thread_id}"),
        ]
    ])

    if _bot:
        await _bot.send_message(
            chat_id=CHAT_ID, text=text, reply_markup=keyboard, parse_mode=None
        )
    else:
        log.warning("[telegram] Would have sent approval request for thread %s", thread_id)


async def send_execution_report(report: str) -> None:
    await send_message(report)


# ── Sync bridges (for sync LangGraph nodes) ──────────────────────────────────

def _run_coro(coro) -> None:
    """
    Run an async coroutine to completion from synchronous code.

    LangGraph nodes are plain sync functions, so they cannot ``await``. The
    previous code called ``send_execution_report(...)`` without awaiting it,
    which silently discarded the coroutine and never sent the message. This
    bridge runs it safely whether or not an event loop is already running on
    the current thread.
    """
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None

    if running is not None and running.is_running():
        # Inside a live loop — run the coroutine on a separate thread/loop
        # so we don't block or re-enter the running loop.
        error: list[BaseException] = []

        def _worker() -> None:
            try:
                asyncio.run(coro)
            except BaseException as exc:  # noqa: BLE001 — surfaced below
                error.append(exc)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        t.join()
        if error:
            raise error[0]
    else:
        asyncio.run(coro)


def send_message_sync(text: str) -> None:
    """Synchronous wrapper around send_message for use inside sync nodes."""
    try:
        _run_coro(send_message(text))
    except Exception as e:  # noqa: BLE001 — notifications must never crash a node
        log.error("[telegram] send_message_sync failed: %s", e)


def send_execution_report_sync(report: str) -> None:
    """Synchronous wrapper around send_execution_report for sync nodes."""
    try:
        _run_coro(send_execution_report(report))
    except Exception as e:  # noqa: BLE001 — notifications must never crash a node
        log.error("[telegram] send_execution_report_sync failed: %s", e)


# ── Approval callback handler ─────────────────────────────────────────────────

async def handle_approval_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Triggered when trader taps ✅ or ❌.

    1. Parse callback_data → approved bool + thread_id
    2. Update graph state
    3. Resume graph execution (runs human_gate_node → execute_node)
    4. Acknowledge button press
    """
    from graph.pipeline import get_graph  # import here to avoid circular at module load
    GRAPH = get_graph()

    query    = update.callback_query
    await query.answer()

    data      = query.data or ""
    action, thread_id = data.split(":", 1) if ":" in data else (data, "")
    approved  = action == "approve"
    note      = f"Trader {'approved' if approved else 'rejected'} at {query.message.date}"

    config = {"configurable": {"thread_id": thread_id}}

    # Inject trader's decision into checkpoint (async saver → async method)
    await GRAPH.aupdate_state(config, {"approved": approved, "approval_note": note})

    status_msg = "✅ Approved — executing orders..." if approved else "❌ Rejected — no trades today."
    await query.edit_message_text(text=f"{query.message.text}\n\n{status_msg}", parse_mode=None)

    if approved:
        # Resume graph from checkpoint — runs human_gate_node → execute_node
        async for event in GRAPH.astream(None, config=config):
            node = list(event.keys())[0] if event else "?"
            log.info("[telegram] resumed: %s", node)


# ── Bot application setup ─────────────────────────────────────────────────────

def build_bot_app() -> Application:
    """Build the telegram bot application. Call once in scheduler.py."""
    if not BOT_TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN not set")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CallbackQueryHandler(handle_approval_callback))
    return app
