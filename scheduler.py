"""
scheduler.py — APScheduler entry point.

Jobs:
  06:00  → run full LangGraph pipeline (research → strategies → portfolio → risk),
           pausing at human_gate_node (INTERRUPT). A run_kind decision selects the
           book: the pead/pairs DAILY book, or the GP quality MONTHLY rebalance on
           the first trading day of the month (config.live_strategies); idle when
           neither applies. The two books never trade on the same run.
  08:30  → send Telegram briefing + approval buttons (resumes after human responds)
  12:00  → reconcile fills + midday portfolio review
  15:30  → reconcile fills + closing prep + performance report
  *:*:00 → live risk monitor + automatic exits (every 60s during market hours):
           stop-loss/drawdown breach, pairs mean-reversion exit, PEAD holding-period exit

Fill reconciliation (journal.reconcile) runs at 12:00 and 15:30 to capture
actual fills for day orders; it is idempotent and never blocks the loop.

Run: python scheduler.py
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta

# Load .env BEFORE importing project modules — several connectors read their
# API keys at import time, so credentials must be in the environment first.
from dotenv import load_dotenv

load_dotenv()

# Configure logging early via the unified setup (level/JSON/file/redaction/
# correlation id all honoured from the environment).
from config.logging_setup import set_correlation_id, setup_logging

setup_logging()
log = logging.getLogger(__name__)

# Validate configuration up front — fail fast on a malformed value rather than
# deep inside a scheduled job later.
from config.settings import get_settings

get_settings()

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from connectors.brokers import get_broker
from control.alerts import notify_alert
from control.channel import get_control_channel
from control.store import record_heartbeat
from control.switch import is_active
from graph.pipeline import get_graph
from graph.state import HedgeFundState
from risk.live_monitor import run_live_risk_check
from risk.rolling_drawdown import get_rolling_dd_guard

# ── Timezone — schedule everything in US market time ─────────────────────────
# IMPORTANT: pass an explicit tzinfo OBJECT, never the bare string "US/Eastern".
# Newer APScheduler (3.11+, which dropped pytz) silently falls back to UTC when
# handed a string, so every job fired 6h early (midday review ran pre-open and
# came back empty). Build a real tzinfo — prefer pytz (required by APScheduler
# <=3.10) and fall back to stdlib zoneinfo (3.11+). Both objects are honored by
# the scheduler AND the per-trigger timezone, which is what actually fixes it.
try:
    import pytz

    EASTERN = pytz.timezone("US/Eastern")
except Exception:  # APScheduler 3.11+ dropped pytz -> stdlib ZoneInfo is accepted
    from zoneinfo import ZoneInfo

    EASTERN = ZoneInfo("America/New_York")


# Thread ID ties all graph runs for the same calendar day together
# → Redis checkpoint resumes from where the graph left off
def _thread_id() -> str:
    return f"run-{date.today().isoformat()}"


# ── Cadence: which book (if any) runs today ──────────────────────────────────
# The GP quality book rebalances MONTHLY (frozen definition), the pead/pairs book
# runs daily. A single 06:00 run_kind decision routes the graph and keeps the two
# books from ever trading on the same run (one thread_id per day).


def _is_first_trading_day_of_month(d: date) -> bool:
    """True iff `d` is the first weekday (Mon-Fri) of its month."""
    if d.weekday() >= 5:
        return False
    return not any(date(d.year, d.month, day).weekday() < 5 for day in range(1, d.day))


def todays_run_kind(live_strategies, d: date) -> str | None:
    """The run kind for `d`, or None when nothing should run (idle):
    * "gp_rebalance" when gp is selected AND it's the first trading day of month;
    * "daily"        when a daily strategy (pead/pairs) is selected;
    * None           otherwise (e.g. gp-only on a non-rebalance day)."""
    live = set(live_strategies or [])
    if "gp" in live and _is_first_trading_day_of_month(d):
        return "gp_rebalance"
    if live & {"pead", "pairs"}:
        return "daily"
    return None


# ── Shared graph instance ─────────────────────────────────────────────────────
GRAPH = get_graph()


# ── Job: 06:00 — Full pipeline run ───────────────────────────────────────────


async def job_morning_pipeline(force_run_kind: str | None = None):
    """
    Start the pipeline. Graph runs until interrupt_before=["human_gate_node"].
    Stores checkpoint in Redis. job_premarket() picks it up at 08:30.

    `force_run_kind` (additive; None for the scheduled 06:00 call) forces the run kind
    instead of the calendar cadence -- used by the on-demand GP rebalance so it flows
    through this exact path. The scheduled call passes nothing, so the cadence is
    unchanged.
    """
    if not is_active():
        log.warning("Kill switch active — halted; skipping morning run.")
        return
    run_kind = force_run_kind or todays_run_kind(get_settings().live_strategies, date.today())
    if run_kind is None:
        log.info("=== 06:00 idle — no book scheduled today (GP is monthly) ===")
        return
    # A rolling-drawdown breach halts GP rebalances (scheduled AND on-demand, which routes
    # through here) until an operator /resume. The daily pead/pairs path is not gated.
    if run_kind == "gp_rebalance" and get_rolling_dd_guard().is_halted():
        log.warning(
            "=== GP rebalance HALTED by rolling-drawdown breach — /resume_gp to re-enable ==="
        )
        await get_control_channel().notify(
            "⚠️ GP rebalance skipped — HALTED by a rolling-drawdown breach. Review, then /resume_gp."
        )
        return
    set_correlation_id(_thread_id())  # tag this run's logs
    log.info("=== 06:00 Morning pipeline starting (run_kind=%s) ===", run_kind)

    equity = get_broker().get_account_equity()
    initial_state = HedgeFundState(
        run_date=date.today().isoformat(),
        capital_usd=equity,
        run_kind=run_kind,
        briefing="",
        pairs_signals=[],
        pead_signals=[],
        gp_signals=[],
        macro_regime={
            "regime": "neutral",
            "vix": 0.0,
            "yield_curve_spread": 0.0,
            "growth": 0.0,
            "confidence": 0.0,
        },
        portfolio_signals=[],
        risk_check={
            "passed": False,
            "var_95": 0.0,
            "max_drawdown": 0.0,
            "gross_exposure": 0.0,
            "net_exposure": 0.0,
            "violations": [],
        },
        approved=None,
        approval_note="",
        orders=[],
        execution_report="",
    )

    config = {"configurable": {"thread_id": _thread_id()}}

    try:
        # Graph runs research → strategies → portfolio → risk → PAUSE
        async for event in GRAPH.astream(initial_state, config=config):
            node = list(event.keys())[0] if event else "?"
            log.info("  completed: %s", node)
        # Only genuinely paused at human_gate if the graph is interrupted there
        # (snapshot.next non-empty). If risk aborted, the graph ran to END — say so
        # instead of the misleading "paused at human_gate" (Defect B).
        snapshot = await GRAPH.aget_state(config)
        if snapshot.next:
            log.info("=== Pipeline paused at human_gate — waiting for approval ===")
        else:
            log.warning("=== Aborted at risk gate — no approval will be requested ===")
        record_heartbeat("pipeline")  # freshness signal for /health (run completed)
    except Exception as e:
        log.error("Pipeline error at 06:00: %s", e, exc_info=True)
        await notify_alert(f"⚠️ Morning pipeline ERROR: {e}")


# ── Job: 08:30 — Send Telegram briefing + approval buttons ───────────────────


async def job_premarket(force: bool = False):
    """
    Read the checkpoint state from Redis (written by job_morning_pipeline),
    extract the briefing + risk_check, and send to Telegram with ✅/❌ buttons.

    The Telegram bot handler (connectors/telegram_connector.py) calls
    GRAPH.update_state(approved=True/False) when the trader responds,
    then invokes the graph to resume.

    `force` (additive; False for the scheduled 08:30 call) sends the approval prompt
    even on a cadence-idle day -- used by the on-demand GP rebalance so the operator is
    prompted now rather than at 08:30.
    """
    if not force and todays_run_kind(get_settings().live_strategies, date.today()) is None:
        log.info("=== 08:30 idle — no book ran today (GP is monthly); no approval to send ===")
        return
    config = {"configurable": {"thread_id": _thread_id()}}

    try:
        snapshot = await GRAPH.aget_state(config)
        state = (snapshot.values if snapshot else None) or {}
        if not state:
            await get_control_channel().notify(
                "⚠️ 08:30 job: no checkpoint found — did 06:00 pipeline run?"
            )
            return

        # Defect B: only send the approval UI if the graph is genuinely paused at
        # human_gate (snapshot.next non-empty). If risk aborted, the graph ran to END —
        # sending buttons would resume a finished graph and execute nothing. Instead,
        # report the risk failure clearly.
        if not snapshot.next:
            violations = (state.get("risk_check") or {}).get("violations") or []
            reasons = "; ".join(violations) if violations else "see logs"
            await get_control_channel().notify(
                f"⚠️ Risk FAILED — no trades today. Reason(s): {reasons}"
            )
            log.warning("=== 08:30: risk aborted — approval UI suppressed ===")
            return

        await get_control_channel().present_approval(
            {
                "briefing": state.get("briefing", ""),
                "risk_check": state.get("risk_check", {}),
                "macro_regime": state.get("macro_regime", {}),
                "thread_id": _thread_id(),
            },
            state.get("portfolio_signals", []),
        )
        log.info("=== 08:30 approval request sent to Telegram ===")
    except Exception as e:
        log.error("08:30 job error: %s", e, exc_info=True)
        await get_control_channel().notify(f"⚠️ Pre-market job ERROR: {e}")


# ── On-demand GP rebalance (GP_REBALANCE_NOW) ─────────────────────────────────
# Runs ONE GP rebalance at startup via the SAME functions as the scheduled first
# -trading-day rebalance -- no rebalance/portfolio logic is duplicated. It flows
# through the full live pipeline (build -> risk gate -> human Telegram gate ->
# execute) and respects gp_dry_run and the kill switch (inherited from
# job_morning_pipeline). Fires exactly once per process (a one-shot scheduler job).

GP_NOW_DELAY_SEC = 15  # let the scheduler + Telegram bot settle before firing


async def _on_demand_gp_rebalance():
    """One on-demand GP rebalance now, then prompt for approval immediately."""
    log.warning(
        "GP_REBALANCE_NOW set — running ONE on-demand GP rebalance now "
        "(same path as the scheduled first-trading-day rebalance)."
    )
    await job_morning_pipeline(force_run_kind="gp_rebalance")
    await job_premarket(force=True)
    log.warning(
        "GP_REBALANCE_NOW is STILL SET — unset it (env) to avoid re-triggering the "
        "on-demand rebalance on the next restart. It is not auto-unset."
    )


def maybe_schedule_gp_rebalance_now(scheduler) -> bool:
    """Enqueue exactly ONE on-demand GP rebalance iff gp_rebalance_now is set AND gp is a
    live strategy. Returns True if enqueued. A one-shot DateTrigger job (fixed id,
    replace_existing) -- fires once per process start, never on the 60s loop."""
    s = get_settings()
    if not s.gp_rebalance_now:
        return False
    if "gp" not in set(s.live_strategies):
        log.warning(
            "GP_REBALANCE_NOW set but 'gp' not in LIVE_STRATEGIES (%s) — nothing to "
            "rebalance; skipping.",
            s.live_strategies,
        )
        return False
    run_at = datetime.now(EASTERN) + timedelta(seconds=GP_NOW_DELAY_SEC)
    scheduler.add_job(
        _on_demand_gp_rebalance,
        DateTrigger(run_date=run_at, timezone=EASTERN),
        id="gp_rebalance_now",
        replace_existing=True,
    )
    log.warning(
        "GP_REBALANCE_NOW=true — enqueued ONE on-demand GP rebalance at %s "
        "(dry_run=%s); fires once this process start.",
        run_at.isoformat(),
        s.gp_dry_run,
    )
    return True


# ── Deferred in-session submission (execution mode: midday_market / market_on_close) ─────────
# market_on_open submits on approval (unchanged). For deferred modes the pre-market pipeline +
# Telegram approval are unchanged; ONLY submission is deferred to an in-session scheduled job that
# resumes TODAY's approved run through execute_node. The job (and a startup reconciliation, for an
# app-down-at-fire-time) validate freshness + window + kill switch + rolling-drawdown halt, and
# FAIL LOUDLY (Telegram) on any refusal -- never a silent skip, never a fallback order type.


async def _deferred_submission_check(now_et: datetime | None = None) -> None:
    from execution.mode import (
        JOB_FAIL_HALTED,
        JOB_FAIL_LATE,
        JOB_FAIL_NOT_APPROVED,
        JOB_FAIL_STALE,
        JOB_SUBMIT,
        deferred_job_action,
        is_deferred,
        resolve_execution_mode,
    )

    s = get_settings()
    try:
        mode = resolve_execution_mode(s.execution_mode)
    except ValueError as e:
        await notify_alert(f"⚠️ Invalid EXECUTION_MODE — deferred submission skipped: {e}")
        return
    if not is_deferred(mode):
        return  # market_on_open submits on approval; nothing deferred

    now_et = now_et or datetime.now(EASTERN)
    thread_id = _thread_id()
    config = {"configurable": {"thread_id": thread_id}}
    try:
        snapshot = await GRAPH.aget_state(config)
    except Exception as e:
        await notify_alert(f"⚠️ Deferred submission ({mode}): cannot read checkpoint — NOT submitted: {e}")
        return
    state = (snapshot.values if snapshot else {}) or {}

    action, reason = deferred_job_action(
        mode,
        now_et,
        s,
        has_pending=bool(snapshot and snapshot.next),
        run_date=state.get("run_date"),
        approved=state.get("approved"),
        approved_at=state.get("approved_at"),
        halted=not is_active(),
        dd_halted=get_rolling_dd_guard().is_halted(),
    )
    if action == JOB_SUBMIT:
        log.warning("[deferred-submit] %s: submitting today's approved rebalance (%s)", mode, thread_id)
        await get_control_channel().resume_and_submit(thread_id)
    elif action in (JOB_FAIL_STALE, JOB_FAIL_NOT_APPROVED, JOB_FAIL_HALTED, JOB_FAIL_LATE):
        log.warning("[deferred-submit] %s NOT submitted: %s", mode, reason)
        await notify_alert(f"⚠️ Deferred submission NOT sent ({mode}): {reason}")
    # JOB_NOOP_* (not deferred / already done / declined / before window) -> quiet


async def job_deferred_submission() -> None:
    """Scheduled at the mode's fire time; submits today's approved deferred rebalance."""
    await _deferred_submission_check()


# ── Fill reconciliation ──────────────────────────────────────────────────────
# Cadence: reconcile journaled orders against actual broker fills at 12:00
# (job_midday) and 15:30 (job_closing) — fill timing for day orders. Idempotent
# (terminal orders skipped), so re-running is safe. A failure NEVER crashes the
# loop. For continuous reconciliation of still-open orders, operators can also
# call _reconcile_fills() from the 60s live-monitor cycle.


def _reconcile_fills(broker) -> None:
    try:
        from analytics.trade_journal import get_journal

        journal = get_journal()
        result = journal.reconcile(broker)
        # ML capture: fill realized outcomes for positions that have now closed.
        outcomes = journal.update_outcomes(broker)
        log.info("Fill reconciliation: %s | ML outcomes: %s", result, outcomes)
    except Exception as e:
        log.warning("Fill reconciliation failed (non-fatal): %s", e)


# ── Job: 12:00 — Midday review ───────────────────────────────────────────────


async def job_midday():
    """Informational only — reconcile fills, then check positions vs plan."""
    broker = get_broker()
    _reconcile_fills(broker)  # capture morning fills
    positions = broker.get_positions()
    lines = ["📊 **Midday Review**"]
    for p in positions:
        pnl = float(p.unrealized_pl)
        lines.append(f"  {p.symbol}: ${float(p.market_value):,.0f} | P&L ${pnl:+,.0f}")
    await get_control_channel().notify("\n".join(lines))


# ── Job: 15:30 — Closing prep ────────────────────────────────────────────────


async def job_closing():
    """EOD summary before market close, plus a performance snapshot/report."""
    broker = get_broker()
    positions = broker.get_positions()
    total_pnl = sum(float(p.unrealized_pl) for p in positions)
    await get_control_channel().notify(
        f"🔔 **Closing Prep — {date.today().isoformat()}**\n"
        f"Open positions: {len(positions)}\n"
        f"Total unrealised P&L: ${total_pnl:+,.0f}"
    )

    # ── Analytics: snapshot equity + send a short performance report ───────────
    # Fully additive and defensive — a failure here must NEVER crash the loop.
    try:
        from analytics.performance import PerformanceReport, format_report_summary, snapshot_equity
        from analytics.trade_journal import get_journal
        from connectors.market_data import get_market_data_service

        journal = get_journal()
        journal.reconcile(broker)  # capture end-of-day fills before reporting
        journal.update_outcomes(broker)  # ML capture: label positions that closed today
        snapshot_equity(journal, broker)  # persist today's equity for the curve
        report = PerformanceReport(
            journal=journal,
            market_data=get_market_data_service(),
            alpaca=broker,
        ).build()
        await get_control_channel().notify(format_report_summary(report))
    except Exception as e:
        log.warning("Closing analytics report failed (non-fatal): %s", e)


# ── Automatic position exits (mean-reversion / holding-period) ───────────────
# Runs every 60s right after the live risk check. Idempotent and fully wrapped —
# manage_exits never closes on uncertainty and never raises; here we only send
# the alerts it returns. This is the "normal" profit/holding exit path, distinct
# from the stop-loss/drawdown breach path in run_live_risk_check().


async def _run_position_exits() -> None:
    try:
        from analytics.trade_journal import get_journal
        from risk.close_guard import get_close_guard
        from risk.position_manager import manage_exits

        broker = get_broker()
        # Share the live monitor's close-attempt budget so a name being hammered
        # by both the stop-loss and the exit path can't dodge the circuit-breaker.
        report = manage_exits(broker, close_guard=get_close_guard())
        for alert in report.get("alerts", []):
            await get_control_channel().notify(alert)
        # ML capture: label any observation whose position just closed (no-op
        # until the closing fills reconcile; idempotent).
        get_journal().update_outcomes(broker)
    except Exception as e:
        log.error("Position exit cycle error: %s", e, exc_info=True)
        await notify_alert(f"⚠️ Position exit cycle ERROR: {e}")


# ── Live risk monitor — runs every 60s during market hours ───────────────────


async def _run_risk_and_exits() -> None:
    """One live-monitor cycle: risk check + position exits. When the kill switch is
    active, skip BOTH (no new stop/exit orders) — existing positions/orders are left
    exactly as-is; the loop keeps running so /resume takes effect on the next tick."""
    if not is_active():
        log.info("Kill switch active — halted; skipping live risk + exit cycle.")
        return
    try:
        await run_live_risk_check()
    except Exception as e:
        log.error("Live risk check error: %s", e, exc_info=True)
        await notify_alert(f"⚠️ Live risk check ERROR: {e}")
    # Profit/holding exits — separate try so a failure here can't affect the risk
    # check (and vice-versa).
    await _run_position_exits()


async def live_risk_loop():
    """
    Async loop independent of LangGraph.
    Checks VaR + stop-losses, then applies mean-reversion / holding-period exits,
    every minute during US market hours (13:30–20:00 UTC).
    """
    while True:
        try:
            # Liveness: written every tick (even off-hours) so /health can detect a
            # wedged/stalled loop via heartbeat staleness. Best-effort (never raises).
            record_heartbeat("live_risk_loop")

            now = datetime.utcnow()
            market_open = now.replace(hour=13, minute=30, second=0, microsecond=0)
            market_close = now.replace(hour=20, minute=0, second=0, microsecond=0)

            if market_open <= now <= market_close and now.weekday() < 5:  # Mon–Fri
                await _run_risk_and_exits()
        except Exception as e:  # a bad tick must not kill the loop — alert and continue
            log.error("Live risk loop iteration error: %s", e, exc_info=True)
            await notify_alert(f"⚠️ Live risk loop ERROR: {e}")

        await asyncio.sleep(60)


# ── Main ──────────────────────────────────────────────────────────────────────


async def main():
    # Create the async Redis checkpoint indexes once, inside the running loop,
    # before any graph run streams a checkpoint.
    from graph.pipeline import asetup_checkpointer

    await asetup_checkpointer()

    scheduler = AsyncIOScheduler(timezone=EASTERN)

    scheduler.add_job(job_morning_pipeline, CronTrigger(hour=6, minute=0, timezone=EASTERN))
    scheduler.add_job(job_premarket, CronTrigger(hour=8, minute=30, timezone=EASTERN))
    scheduler.add_job(job_midday, CronTrigger(hour=12, minute=0, timezone=EASTERN))
    scheduler.add_job(job_closing, CronTrigger(hour=15, minute=30, timezone=EASTERN))

    # Reset live-risk session baseline at the open (09:30 ET)
    from risk.live_monitor import reset_session

    scheduler.add_job(reset_session, CronTrigger(hour=9, minute=30, timezone=EASTERN))

    # ── Deferred in-session submission job (execution mode step B). Registered AT STARTUP (not on
    #    approval), only when a deferred mode is active. misfire_grace_time=None -> if the scheduler
    #    was paused it still fires (late) and the job self-validates the window + fails loud. For a
    #    full process-down-at-fire-time, the startup reconciliation below recovers or LOUD-alerts. ─
    from execution.mode import deferred_fire_time_et, is_deferred, resolve_execution_mode

    try:
        _mode = resolve_execution_mode(get_settings().execution_mode)
    except ValueError as e:
        _mode = None
        await notify_alert(f"⚠️ Invalid EXECUTION_MODE at startup — deferred submission NOT scheduled: {e}")
    if _mode and is_deferred(_mode):
        _fire = deferred_fire_time_et(_mode, get_settings())
        _fh, _fm = (int(x) for x in _fire.split(":"))
        scheduler.add_job(
            job_deferred_submission,
            CronTrigger(hour=_fh, minute=_fm, timezone=EASTERN),
            id="deferred_submission",
            replace_existing=True,
            misfire_grace_time=None,  # run no matter how late; the job validates the window + fails loud
            coalesce=True,
        )
        # Startup reconciliation for an app-down-at-fire-time: recover if still in-window, else LOUD alert.
        scheduler.add_job(
            _deferred_submission_check,
            DateTrigger(run_date=datetime.now(EASTERN) + timedelta(seconds=GP_NOW_DELAY_SEC), timezone=EASTERN),
            id="deferred_submission_reconcile",
            replace_existing=True,
        )
        log.warning("Execution mode %s: deferred submission job registered at %s ET (+ startup reconcile).", _mode, _fire)

    scheduler.start()
    log.info("Scheduler started. Live risk monitor running.")

    # ── Start the control-channel runtime (Telegram: receives ✅/❌ callbacks) ──
    bot_app = get_control_channel().build_app()
    await bot_app.initialize()
    await bot_app.start()
    await bot_app.updater.start_polling()
    log.info("Telegram bot polling started.")

    # ── On-demand GP rebalance kickoff (GP_REBALANCE_NOW) — fires once, shortly after
    #    the bot is up; no-op unless the flag is set. ──
    maybe_schedule_gp_rebalance_now(scheduler)

    try:
        # Run risk monitor concurrently with scheduler + bot
        await live_risk_loop()
    finally:
        await bot_app.updater.stop()
        await bot_app.stop()
        await bot_app.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
