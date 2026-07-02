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
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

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
CHAT_ID = _parse_chat_id(os.getenv("TELEGRAM_CHAT_ID"))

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


def _build_approval_view(
    *,
    briefing: str,
    risk_check: "RiskCheck",
    portfolio_signals: list["PortfolioSignal"],
    macro_regime: "MacroRegime",
    selected: list[str],
    thread_id: str,
):
    """Render the per-position approval message text + inline keyboard for a given
    selection. Shared by the initial send and every re-render on a button tap so the view
    is rebuilt from state each time (no accumulation). Returns (text, InlineKeyboardMarkup).

    Every position starts UNSELECTED — nothing runs unless the trader explicitly approves
    it (the zero-error default). callback_data encodes action:thread_id[:ticker]."""
    chosen = set(selected)
    regime_emoji = {"risk_on": "🟢", "neutral": "🟡", "risk_off": "🔴"}
    r = macro_regime or {}
    lines = [
        f"📋 **Morning Brief — {thread_id}**",
        "",
        f"Regime: {regime_emoji.get(r.get('regime',''), '⚪')} {r.get('regime','?').upper()}",
        f"VIX: {r.get('vix', 0):.1f} | 10Y-2Y: {r.get('yield_curve_spread', 0):.2f}%",
        "",
        "**Proposed Positions** (✅ = will execute):",
    ]
    for sig in portfolio_signals:
        mark = "✅" if sig["ticker"] in chosen else "❌"
        direction = "⬆️" if sig["side"] == "long" else "⬇️"
        lines.append(
            f"  {mark} {direction} {sig['ticker']} ${sig['size_usd']:,.0f} [{sig['strategy']}]"
        )

    lines += [
        "",
        f"**Risk:** VaR ${(risk_check or {}).get('var_95', 0):,.0f} | "
        f"Gross ${(risk_check or {}).get('gross_exposure', 0):,.0f}",
        "",
        "**Briefing Summary:**",
        briefing[:600] + ("…" if len(briefing) > 600 else ""),
        "",
        f"Selected: {', '.join(selected) if selected else 'none'} — "
        "tap ✅/❌ per position, then ▶️ Execute selected.",
    ]
    text = "\n".join(lines)

    rows = []
    for sig in portfolio_signals:
        t = sig["ticker"]
        rows.append(
            [
                InlineKeyboardButton(f"✅ {t}", callback_data=f"pa:{thread_id}:{t}"),
                InlineKeyboardButton(f"❌ {t}", callback_data=f"pr:{thread_id}:{t}"),
            ]
        )
    rows.append(
        [
            InlineKeyboardButton("▶️ Execute selected", callback_data=f"exec:{thread_id}"),
            InlineKeyboardButton("✖️ Cancel (no trades)", callback_data=f"cancel:{thread_id}"),
        ]
    )
    return text, InlineKeyboardMarkup(rows)


async def send_briefing_with_approval(
    briefing: str,
    risk_check: "RiskCheck",
    portfolio_signals: list["PortfolioSignal"],
    macro_regime: "MacroRegime",
    thread_id: str,
) -> None:
    """
    Send the morning briefing + portfolio plan + risk summary with PER-POSITION ✅/❌
    buttons. Every position starts UNSELECTED (nothing executes unless explicitly
    approved). callback_data encodes the thread_id so the bot knows which graph to resume.
    """
    text, keyboard = _build_approval_view(
        briefing=briefing,
        risk_check=risk_check,
        portfolio_signals=portfolio_signals,
        macro_regime=macro_regime,
        selected=[],  # zero-error default: approve nothing until the trader taps ✅
        thread_id=thread_id,
    )
    if _bot:
        await _bot.send_message(chat_id=CHAT_ID, text=text, reply_markup=keyboard, parse_mode=None)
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


async def _resume_and_execute(GRAPH, config, thread_id: str) -> None:
    """Resume the graph from the checkpoint (human_gate_node → execute_node). This is an
    automated path with no operator watching, so a failure here is ALERTED (not just
    logged) — execution errors must never be swallowed. The execution report itself is
    sent from inside execute_node once the resume reaches it."""
    try:
        async for event in GRAPH.astream(None, config=config):
            node = list(event.keys())[0] if event else "?"
            log.info("[telegram] resumed %s: %s", thread_id, node)
    except Exception as e:
        log.error("[telegram] resume/execute failed: %s", e, exc_info=True)
        from control.alerts import notify_alert

        await notify_alert(f"⚠️ Execution error: {e}")


async def handle_approval_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Per-position approval. Buttons: ✅/❌ per proposed position (toggles selection),
    ▶️ Execute selected (resume with the approved subset), ✖️ Cancel (no trades).

    callback_data = action:thread_id[:ticker] where action ∈ {pa, pr, exec, cancel}.
    Each ✅/❌ tap persists the selection into graph state (selected_tickers) so a future
    UI drives the same decisions; only 'exec' resumes the graph.
    """
    from graph.pipeline import get_graph  # import here to avoid circular at module load

    GRAPH = get_graph()

    query = update.callback_query
    await query.answer()

    parts = (query.data or "").split(":")
    action = parts[0] if parts else ""
    thread_id = parts[1] if len(parts) > 1 else ""
    ticker = parts[2] if len(parts) > 2 else ""
    config = {"configurable": {"thread_id": thread_id}}

    snapshot = await GRAPH.aget_state(config)
    state = (snapshot.values if snapshot else {}) or {}
    signals = state.get("portfolio_signals") or []
    valid = [s["ticker"] for s in signals]
    selected = set(state.get("selected_tickers") or [])

    # ── Per-position toggle ───────────────────────────────────────────────────
    if action in ("pa", "pr"):
        if action == "pa":
            selected.add(ticker)
        else:
            selected.discard(ticker)
        new_sel = [t for t in valid if t in selected]  # keep proposal order; drop unknowns
        await GRAPH.aupdate_state(config, {"selected_tickers": new_sel})
        text, keyboard = _build_approval_view(
            briefing=state.get("briefing", ""),
            risk_check=state.get("risk_check", {}),
            portfolio_signals=signals,
            macro_regime=state.get("macro_regime", {}),
            selected=new_sel,
            thread_id=thread_id,
        )
        try:
            await query.edit_message_text(text=text, reply_markup=keyboard, parse_mode=None)
        except Exception as e:  # e.g. "message is not modified" on a no-op re-tap
            log.debug("[telegram] approval re-render skipped: %s", e)
        return

    # ── Cancel — no trades, no resume ─────────────────────────────────────────
    if action == "cancel":
        await GRAPH.aupdate_state(config, {"approved": False, "approval_note": "cancelled"})
        await query.edit_message_text(
            text=f"{query.message.text}\n\n✖️ Cancelled — no trades today.", parse_mode=None
        )
        return

    # ── Execute selected ──────────────────────────────────────────────────────
    if action == "exec":
        # Defect B: if the run is already closed (risk fail/abort → graph ran to END,
        # snapshot.next empty), do NOT resume — that would claim execution while doing
        # nothing. Tell the trader plainly instead.
        if not snapshot.next:
            await query.edit_message_text(
                text=f"{query.message.text}\n\n"
                "⚠️ This run is already closed (risk fail/abort) — nothing to execute.",
                parse_mode=None,
            )
            return
        sel_list = [t for t in valid if t in selected]
        await GRAPH.aupdate_state(
            config,
            {
                "approved": True,
                "selected_tickers": sel_list,
                "approval_note": f"approved {len(sel_list)} position(s)",
            },
        )
        summary = ", ".join(sel_list) if sel_list else "none"
        await query.edit_message_text(
            text=f"{query.message.text}\n\n✅ Executing selected: {summary}", parse_mode=None
        )
        await _resume_and_execute(GRAPH, config, thread_id)


# ── /why command — per-position rationale for today's brief ──────────────────


def _authorized(update: Update) -> bool:
    """Only respond to the configured trader chat; ignore everyone else."""
    chat = getattr(update, "effective_chat", None)
    return bool(chat and CHAT_ID and chat.id == CHAT_ID)


def _chunk(text: str, limit: int = 4000) -> list[str]:
    """Split a message into Telegram-safe pieces (< 4096 chars), on line breaks
    where possible, hard-splitting any single over-long line."""
    parts: list[str] = []
    cur = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


async def handle_why_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /why — explain each proposed position in today's brief: the REAL figures from
    the Redis checkpoint plus a one-sentence LLM rationale per position. Read-only;
    never crashes the bot (LLM errors degrade to numbers-only inside the builder).
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    chat = update.effective_chat
    try:
        from datetime import date

        from agents.why_explainer import build_why_report, llm_explain
        from graph.pipeline import get_graph

        thread_id = f"run-{date.today().isoformat()}"
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await get_graph().aget_state(config)
        state = (snapshot.values if snapshot else None) or {}

        if not state.get("portfolio_signals"):
            await chat.send_message("No active brief for today yet.")
            return

        report = build_why_report(
            state.get("portfolio_signals") or [],
            state.get("pairs_signals") or [],
            state.get("pead_signals") or [],
            state.get("macro_regime") or {},
            explain_fn=llm_explain,
            run_label=thread_id,
        )
        for piece in _chunk(report):
            await chat.send_message(piece, parse_mode=None)
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /why failed: %s", e, exc_info=True)
        try:
            await chat.send_message("⚠️ /why is temporarily unavailable.")
        except Exception:
            pass


# ── /status command — live portfolio snapshot (read-only, broker-direct) ─────


async def handle_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /status — a LIVE snapshot pulled straight from the broker (NOT the Redis
    checkpoint): equity + total/daily return, open positions with since-entry and
    today P&L. Read-only; never crashes or hangs the bot.
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    chat = update.effective_chat
    try:
        from config.settings import get_settings
        from connectors.brokers import get_broker
        from connectors.status import build_status_report

        broker = get_broker()
        try:
            snapshot = broker.get_account_snapshot()
        except Exception as e:  # account totals unavailable (e.g. IBKR stub) → degrade
            log.warning("[telegram] /status account snapshot unavailable: %s", e)
            snapshot = {}
        positions = broker.get_positions()

        report = build_status_report(
            snapshot or {}, positions or [], get_settings().status_starting_equity_usd
        )
        for piece in _chunk(report):
            await chat.send_message(piece, parse_mode=None)
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /status failed: %s", e, exc_info=True)
        try:
            await chat.send_message("⚠️ /status temporarily unavailable.")
        except Exception:
            pass


async def handle_halt_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /halt [reason] — global kill switch: DEACTIVATE the bot. Stops NEW automated
    activity (morning pipeline, live risk/exit loop, order submission). Open positions
    and working orders are NOT touched. Authorized chat only; /resume re-enables.
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    chat = update.effective_chat
    reason = " ".join(context.args).strip() if getattr(context, "args", None) else ""
    try:
        from control.switch import halt

        halt(reason)
        await chat.send_message(
            "🛑 Bot deactivated — no new trades/loops. Open positions untouched. "
            "/resume to re-enable."
        )
    except Exception as e:  # never crash the bot; tell the operator it did NOT persist
        log.error("[telegram] /halt failed: %s", e, exc_info=True)
        try:
            await chat.send_message("⚠️ /halt FAILED — control plane unreachable. Bot state UNCHANGED.")
        except Exception:
            pass


async def handle_resume_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/resume — global kill switch: RE-ACTIVATE the bot. Authorized chat only."""
    if not _authorized(update):
        return  # silently ignore non-owner chats
    chat = update.effective_chat
    try:
        from control.switch import resume

        resume()
        await chat.send_message("✅ Bot re-activated.")
    except Exception as e:
        log.error("[telegram] /resume failed: %s", e, exc_info=True)
        try:
            await chat.send_message("⚠️ /resume FAILED — control plane unreachable. Bot state UNCHANGED.")
        except Exception:
            pass


async def handle_health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /health — structured system health: broker, Redis, market data, live-loop liveness,
    last pipeline run, and kill-switch state. Probes run off the event loop (to_thread) so
    a slow/blocking check can't hang the bot. Read-only; never crashes the bot.
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    chat = update.effective_chat
    try:
        from control.health import format_health_report, health_check

        report = await asyncio.to_thread(health_check)  # blocking probes off the loop
        for piece in _chunk(format_health_report(report)):
            await chat.send_message(piece, parse_mode=None)
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /health failed: %s", e, exc_info=True)
        try:
            await chat.send_message("⚠️ /health temporarily unavailable.")
        except Exception:
            pass


# ── Bot application setup ─────────────────────────────────────────────────────


async def _on_bot_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Bot-level catch-all: any unhandled handler exception is logged AND alerted, so a
    failure in a command/callback is never silently swallowed."""
    err = getattr(context, "error", None)
    log.error("[telegram] unhandled bot error: %s", err, exc_info=err)
    try:
        from control.alerts import notify_alert

        await notify_alert(f"⚠️ Telegram bot error: {err}")
    except Exception:  # the error handler itself must never raise
        pass


def build_bot_app() -> Application:
    """Build the telegram bot application. Call once in scheduler.py."""
    if not BOT_TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN not set")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("why", handle_why_command))
    app.add_handler(CommandHandler("status", handle_status_command))
    app.add_handler(CommandHandler("halt", handle_halt_command))
    app.add_handler(CommandHandler("resume", handle_resume_command))
    app.add_handler(CommandHandler("health", handle_health_command))
    app.add_handler(CallbackQueryHandler(handle_approval_callback))
    app.add_error_handler(_on_bot_error)
    return app
