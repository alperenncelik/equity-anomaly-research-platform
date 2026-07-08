"""
connectors/telegram_connector.py

The Telegram ADAPTER for the operator surface. All outbound sends and inbound commands
now go through `TelegramControlChannel` (a control.channel.ControlChannel), so the engine
never talks to Telegram directly — swapping in a web UI means adding another adapter.

This module holds only the Telegram-specific pieces:
  * the bot + owner-chat auth (_authorized) and message chunking (_chunk);
  * outbound rendering (notify/alert/send_report/present_approval) including the
    edit-in-place behavior for the per-position approval message;
  * the thin python-telegram-bot handlers (auth + "never crash the bot" + delegate to the
    channel's inbound actions) and build_bot_app.

The engine-facing logic (why/status/health/halt/resume/approval) lives in
control.channel.BaseControlChannel and is NOT duplicated here.

Uses python-telegram-bot v20 (async).
Bot token: TELEGRAM_BOT_TOKEN env var
Chat ID:   TELEGRAM_CHAT_ID env var (your personal chat with the bot)
"""

from __future__ import annotations

import logging
import os
from contextvars import ContextVar
from typing import TYPE_CHECKING, Optional

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from config.settings import get_settings
from control.channel import BaseControlChannel, _run_coro, get_control_channel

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

if not BOT_TOKEN:
    log.warning("[telegram] TELEGRAM_BOT_TOKEN not set — messages will be logged, not sent")
elif not CHAT_ID:
    log.warning("[telegram] TELEGRAM_CHAT_ID not set/invalid — messages cannot be delivered")

# During an approval callback, the current query is stashed here (task-local) so the
# channel's outbound methods edit that message in place instead of sending a new one —
# preserving the exact approval UX. None outside a callback.
_active_query: ContextVar[Optional[object]] = ContextVar("_active_query", default=None)


# ── Low-level send primitives ─────────────────────────────────────────────────


def _new_bot() -> Optional[Bot]:
    """A FRESH Bot for ONE outbound send. Callers MUST use it via `async with` so its
    httpx client is created and shut down on the CURRENT running loop.

    WHY (event-loop bug): a module-level Bot singleton binds its httpx.AsyncClient to
    the first loop that drives it. Outbound sends reach here from BOTH the persistent
    scheduler loop AND throwaway asyncio.run() loops (the _run_coro sync bridge used by
    sync graph nodes). When such a throwaway loop closes, the singleton's client is left
    bound to a dead loop, and the next send from the live risk loop raised
    'Unknown error in HTTP implementation: RuntimeError(Event loop is closed)'. A fresh
    Bot per send, opened/closed within the running loop, can never touch a closed loop.
    Returns None when no token is configured (messages are logged, not sent). This
    factory is the injection seam for tests."""
    return Bot(token=BOT_TOKEN) if BOT_TOKEN else None


async def _send_new(text: str) -> None:
    bot = _new_bot()
    if bot is None:
        log.warning("[telegram] No bot token — would have sent: %s", text[:80])
        return
    async with bot:  # initialize()/shutdown(): the httpx client lives only on THIS loop
        await bot.send_message(chat_id=CHAT_ID, text=text, parse_mode=None)


async def send_message(text: str) -> None:
    """Back-compat outbound primitive (a new message to the owner chat)."""
    await _send_new(text)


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


_MAX_LISTED_POSITIONS = 60  # keep the message body well under Telegram's 4096-char limit


def use_whole_basket_approval(portfolio_signals, settings=None) -> bool:
    """True when the book must be approved as ONE UNIT (single Approve-all/Reject-all
    keyboard) rather than per-position: it holds a whole-basket strategy (e.g. the
    dollar/sector-neutral gp factor book, where cherry-picking would break neutrality)
    OR it has too many positions for a per-position Telegram keyboard."""
    s = settings or get_settings()
    strategies = set(s.approval_whole_basket_strategies)
    sigs = portfolio_signals or []
    if any(sig.get("strategy") in strategies for sig in sigs):
        return True
    return len(sigs) >= s.approval_whole_basket_min_positions


def _build_approval_view(
    *,
    briefing: str,
    risk_check: "RiskCheck",
    portfolio_signals: list["PortfolioSignal"],
    macro_regime: "MacroRegime",
    selected: list[str],
    thread_id: str,
    whole_basket: bool = False,
):
    """Render the approval message text + inline keyboard.

    Per-position mode (small pead/pairs books): ✅/❌ toggles per name + Execute selected.
    Whole-basket mode (`whole_basket=True`; e.g. the gp factor book): a single
    Approve-all/Reject-all keyboard -- no per-position toggles, because a systematic
    factor rebalance must trade as one unit to preserve its dollar/sector-neutrality.
    callback_data = action:thread_id[:ticker]."""
    chosen = set(selected)
    regime_emoji = {"risk_on": "🟢", "neutral": "🟡", "risk_off": "🔴"}
    r = macro_regime or {}
    n = len(portfolio_signals)
    lines = [
        f"📋 **Morning Brief — {thread_id}**",
        "",
        f"Regime: {regime_emoji.get(r.get('regime',''), '⚪')} {r.get('regime','?').upper()}",
        f"VIX: {r.get('vix', 0):.1f} | 10Y-2Y: {r.get('yield_curve_spread', 0):.2f}%",
        "",
        (
            f"**Proposed Basket** ({n} positions):"
            if whole_basket
            else "**Proposed Positions** (✅ = will execute):"
        ),
    ]
    for sig in portfolio_signals[:_MAX_LISTED_POSITIONS]:
        mark = "•" if whole_basket else ("✅" if sig["ticker"] in chosen else "❌")
        direction = "⬆️" if sig["side"] == "long" else "⬇️"
        lines.append(
            f"  {mark} {direction} {sig['ticker']} ${sig['size_usd']:,.0f} [{sig['strategy']}]"
        )
    if n > _MAX_LISTED_POSITIONS:
        lines.append(f"  … and {n - _MAX_LISTED_POSITIONS} more")

    footer = (
        "Systematic factor rebalance — approve/reject as ONE UNIT "
        "(cherry-picking would break its dollar/sector-neutrality)."
        if whole_basket
        else (
            f"Selected: {', '.join(selected) if selected else 'none'} — "
            "tap ✅/❌ per position, then ▶️ Execute selected."
        )
    )
    lines += [
        "",
        f"**Risk:** VaR ${(risk_check or {}).get('var_95', 0):,.0f} | "
        f"Gross ${(risk_check or {}).get('gross_exposure', 0):,.0f}",
        "",
        "**Briefing Summary:**",
        briefing[:600] + ("…" if len(briefing) > 600 else ""),
        "",
        footer,
    ]
    text = "\n".join(lines)

    if whole_basket:
        rows = [
            [
                InlineKeyboardButton(
                    f"✅ Approve entire basket ({n} positions)",
                    callback_data=f"approveall:{thread_id}",
                ),
            ],
            [InlineKeyboardButton("❌ Reject all", callback_data=f"cancel:{thread_id}")],
        ]
        return text, InlineKeyboardMarkup(rows)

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


# ── The Telegram control channel (outbound + transport glue) ──────────────────


class TelegramControlChannel(BaseControlChannel):
    """Telegram adapter. Implements the outbound methods; inbound engine logic is
    inherited from BaseControlChannel."""

    async def notify(self, text: str) -> None:
        q = _active_query.get()
        if q is not None:
            # Inside an approval callback → edit the message in place (append status).
            await q.edit_message_text(text=f"{q.message.text}\n\n{text}", parse_mode=None)
            return
        await _send_new(text)

    async def alert(self, text: str) -> None:
        # Alerts are always out-of-band new messages (never edit an approval message).
        await _send_new(text)

    async def send_report(self, text: str) -> None:
        for piece in _chunk(text):
            await _send_new(piece)

    async def present_approval(
        self, run_summary: dict, positions: list, selected: Optional[list] = None
    ) -> None:
        text, keyboard = _build_approval_view(
            briefing=run_summary.get("briefing", ""),
            risk_check=run_summary.get("risk_check", {}),
            portfolio_signals=positions,
            macro_regime=run_summary.get("macro_regime", {}),
            selected=selected or [],
            thread_id=run_summary.get("thread_id", ""),
            whole_basket=use_whole_basket_approval(positions),
        )
        q = _active_query.get()
        if q is not None:
            try:
                await q.edit_message_text(text=text, reply_markup=keyboard, parse_mode=None)
            except Exception as e:  # e.g. "message is not modified" on a no-op re-tap
                log.debug("[telegram] approval re-render skipped: %s", e)
            return
        bot = _new_bot()
        if bot is not None:
            async with bot:  # fresh client on the current loop (never a stale loop)
                await bot.send_message(
                    chat_id=CHAT_ID, text=text, reply_markup=keyboard, parse_mode=None
                )
        else:
            log.warning(
                "[telegram] Would have sent approval request for thread %s",
                run_summary.get("thread_id"),
            )

    def build_app(self) -> Application:
        return build_bot_app()


# ── Back-compat outbound wrappers (kept for existing callers/tests) ───────────


async def send_execution_report(report: str) -> None:
    await send_message(report)


def send_message_sync(text: str) -> None:
    """Synchronous wrapper around send_message for use inside sync code."""
    try:
        _run_coro(send_message(text))
    except Exception as e:  # noqa: BLE001 — notifications must never crash a node
        log.error("[telegram] send_message_sync failed: %s", e)


def send_execution_report_sync(report: str) -> None:
    """Synchronous execution-report send for sync graph nodes (routes through the channel)."""
    from control.channel import send_report_sync

    send_report_sync(report)


async def send_briefing_with_approval(
    briefing: str,
    risk_check: "RiskCheck",
    portfolio_signals: list["PortfolioSignal"],
    macro_regime: "MacroRegime",
    thread_id: str,
) -> None:
    """Send the morning briefing + per-position approval UI (through the control channel)."""
    await get_control_channel().present_approval(
        {
            "briefing": briefing,
            "risk_check": risk_check,
            "macro_regime": macro_regime,
            "thread_id": thread_id,
        },
        portfolio_signals,
        [],
    )


# ── python-telegram-bot handlers (auth + defensive + delegate to the channel) ─


async def _safe_fallback(update: Update, text: str) -> None:
    """Best-effort fallback reply; the command must never crash the bot."""
    try:
        await update.effective_chat.send_message(text)
    except Exception:
        pass


async def handle_why_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /why — explain each proposed position in today's brief. Read-only; never crashes the
    bot (LLM errors degrade to numbers-only inside the builder).
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    try:
        from datetime import date

        await get_control_channel().why(f"run-{date.today().isoformat()}")
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /why failed: %s", e, exc_info=True)
        await _safe_fallback(update, "⚠️ /why is temporarily unavailable.")


async def handle_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/status — a LIVE broker snapshot (equity, returns, positions). Read-only."""
    if not _authorized(update):
        return  # silently ignore non-owner chats
    try:
        await get_control_channel().status()
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /status failed: %s", e, exc_info=True)
        await _safe_fallback(update, "⚠️ /status temporarily unavailable.")


async def handle_halt_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /halt [reason] — global kill switch: DEACTIVATE the bot. Stops NEW automated activity;
    open positions and working orders are NOT touched. Authorized chat only.
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    reason = " ".join(context.args).strip() if getattr(context, "args", None) else ""
    try:
        await get_control_channel().halt(reason)
    except Exception as e:  # never crash the bot; tell the operator it did NOT persist
        log.error("[telegram] /halt failed: %s", e, exc_info=True)
        await _safe_fallback(
            update, "⚠️ /halt FAILED — control plane unreachable. Bot state UNCHANGED."
        )


async def handle_resume_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/resume — global kill switch: RE-ACTIVATE the bot. Authorized chat only."""
    if not _authorized(update):
        return  # silently ignore non-owner chats
    try:
        await get_control_channel().resume()
    except Exception as e:
        log.error("[telegram] /resume failed: %s", e, exc_info=True)
        await _safe_fallback(
            update, "⚠️ /resume FAILED — control plane unreachable. Bot state UNCHANGED."
        )


async def handle_resume_gp_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/resume_gp — clear ONLY the rolling-drawdown halt on the GP book (separate from
    the global /resume, which never touches this). Authorized chat only."""
    if not _authorized(update):
        return  # silently ignore non-owner chats
    try:
        await get_control_channel().resume_gp()
    except Exception as e:
        log.error("[telegram] /resume_gp failed: %s", e, exc_info=True)
        await _safe_fallback(
            update, "⚠️ /resume_gp FAILED — state UNCHANGED; the GP book stays halted."
        )


async def handle_health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /health — structured system health (broker, Redis, market data, live-loop liveness,
    last pipeline run, kill-switch state). Probes run off the loop. Read-only.
    """
    if not _authorized(update):
        return  # silently ignore non-owner chats
    try:
        await get_control_channel().health()
    except Exception as e:  # the command must NEVER crash or hang the bot
        log.error("[telegram] /health failed: %s", e, exc_info=True)
        await _safe_fallback(update, "⚠️ /health temporarily unavailable.")


async def handle_approval_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Approval buttons. callback_data = action:thread_id[:ticker], action ∈
    {pa, pr, exec, cancel, approveall}. `approveall` approves the whole basket (factor
    rebalance). Parses the tap and delegates to the channel's inbound actions;
    the current query is stashed so the channel edits this message in place.
    """
    query = update.callback_query
    await query.answer()

    parts = (query.data or "").split(":")
    action = parts[0] if parts else ""
    thread_id = parts[1] if len(parts) > 1 else ""
    ticker = parts[2] if len(parts) > 2 else ""

    channel = get_control_channel()
    token = _active_query.set(query)
    try:
        if action == "pa":
            await channel.approve_position(thread_id, ticker)
        elif action == "pr":
            await channel.reject_position(thread_id, ticker)
        elif action == "cancel":
            await channel.cancel(thread_id)
        elif action == "exec":
            await channel.execute_selected(thread_id)
        elif action == "approveall":
            await channel.approve_all(thread_id)
    finally:
        _active_query.reset(token)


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
    app.add_handler(CommandHandler("resume_gp", handle_resume_gp_command))
    app.add_handler(CommandHandler("health", handle_health_command))
    app.add_handler(CallbackQueryHandler(handle_approval_callback))
    app.add_error_handler(_on_bot_error)
    return app
