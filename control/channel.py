"""control/channel.py — the transport-agnostic operator surface.

`ControlChannel` is the single seam between the engine and whatever talks to the operator
(Telegram today, a web UI tomorrow). The engine only ever calls channel methods; no engine
module imports a transport directly.

Two sides:
  * OUTBOUND (engine → operator): notify / alert / send_report / present_approval.
  * INBOUND (operator → engine): why / status / health / halt / resume /
    approve_position / reject_position / execute_selected / cancel. The transport parses
    operator input and invokes these; the shared engine logic lives here (in
    BaseControlChannel), so every transport behaves identically and nothing is duplicated.

BaseControlChannel implements the inbound actions by calling the already-transport-agnostic
engine functions (why_explainer / status / control.switch / control.health / the graph
checkpoint) and delivering results via the abstract OUTBOUND methods. A concrete adapter
(e.g. TelegramControlChannel) only implements outbound + transport glue.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Optional, Protocol, runtime_checkable

from config.settings import get_settings

log = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    """UTC ISO timestamp stamped into state at approval time (for deferred-submission freshness)."""
    return datetime.now(timezone.utc).isoformat()


@runtime_checkable
class ControlChannel(Protocol):
    # ── outbound: engine → operator ──
    async def notify(self, text: str) -> None: ...
    async def alert(self, text: str) -> None: ...
    async def send_report(self, text: str) -> None: ...
    async def present_approval(
        self, run_summary: dict, positions: list, selected: Optional[list] = None
    ) -> None: ...

    # ── inbound: operator → engine (invoked by the transport) ──
    async def why(self, thread_id: str) -> None: ...
    async def status(self) -> None: ...
    async def health(self) -> None: ...
    async def halt(self, reason: str = "") -> None: ...
    async def resume(self) -> None: ...
    async def resume_gp(self) -> None: ...
    async def approve_position(self, thread_id: str, ticker: str) -> None: ...
    async def reject_position(self, thread_id: str, ticker: str) -> None: ...
    async def execute_selected(self, thread_id: str) -> None: ...
    async def approve_all(self, thread_id: str) -> None: ...
    async def cancel(self, thread_id: str) -> None: ...


def _run_summary(state: dict, thread_id: str) -> dict:
    """The transport-agnostic slice of state a channel needs to render the approval UI."""
    return {
        "briefing": state.get("briefing", ""),
        "risk_check": state.get("risk_check", {}),
        "macro_regime": state.get("macro_regime", {}),
        "thread_id": thread_id,
    }


class BaseControlChannel(ABC):
    """Shared inbound engine logic; subclasses implement the outbound transport methods."""

    # ── outbound (implemented by the transport adapter) ──
    @abstractmethod
    async def notify(self, text: str) -> None: ...

    @abstractmethod
    async def alert(self, text: str) -> None: ...

    @abstractmethod
    async def send_report(self, text: str) -> None: ...

    @abstractmethod
    async def present_approval(
        self, run_summary: dict, positions: list, selected: Optional[list] = None
    ) -> None: ...

    # ── inbound: read-only reports ──
    async def why(self, thread_id: str) -> None:
        from agents.why_explainer import build_why_report, llm_explain
        from graph.pipeline import get_graph

        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await get_graph().aget_state(config)
        state = (snapshot.values if snapshot else None) or {}
        if not state.get("portfolio_signals"):
            await self.notify("No active brief for today yet.")
            return
        report = build_why_report(
            state.get("portfolio_signals") or [],
            state.get("pairs_signals") or [],
            state.get("pead_signals") or [],
            state.get("macro_regime") or {},
            explain_fn=llm_explain,
            run_label=thread_id,
        )
        await self.send_report(report)

    async def status(self) -> None:
        from connectors.brokers import get_broker
        from connectors.status import build_status_report

        broker = get_broker()
        try:
            snapshot = broker.get_account_snapshot()
        except Exception as e:  # account totals unavailable (e.g. IBKR stub) → degrade
            log.warning("[control] status account snapshot unavailable: %s", e)
            snapshot = {}
        positions = broker.get_positions()
        report = build_status_report(
            snapshot or {}, positions or [], get_settings().status_starting_equity_usd
        )
        await self.send_report(report)

    async def health(self) -> None:
        from control.health import format_health_report, health_check

        report = await asyncio.to_thread(health_check)  # blocking probes off the loop
        await self.send_report(format_health_report(report))

    # ── inbound: kill switch ──
    async def halt(self, reason: str = "") -> None:
        from control.switch import halt as _halt

        _halt(reason)
        await self.notify(
            "🛑 Bot deactivated — no new trades/loops. Open positions untouched. "
            "/resume to re-enable."
        )

    async def resume(self) -> None:
        from control.switch import resume as _resume

        _resume()
        await self.notify("✅ Bot re-activated.")

    async def resume_gp(self) -> None:
        """Clear ONLY the rolling-drawdown halt on the GP book -- a DELIBERATE, separate
        action from the global /resume, so a kill-switch resume never silently re-enables
        a drawdown-halted book. The operator must review the drawdown, then run this."""
        from risk.rolling_drawdown import get_rolling_dd_guard

        guard = get_rolling_dd_guard()
        was_halted = guard.is_halted()
        guard.resume()
        if was_halted:
            await self.notify("✅ Rolling-drawdown halt CLEARED — GP rebalances re-enabled.")
        else:
            await self.notify("ℹ️ No rolling-drawdown halt was active — nothing to clear.")

    # ── inbound: per-position approval ──
    async def approve_position(self, thread_id: str, ticker: str) -> None:
        await self._toggle_position(thread_id, ticker, select=True)

    async def reject_position(self, thread_id: str, ticker: str) -> None:
        await self._toggle_position(thread_id, ticker, select=False)

    async def _toggle_position(self, thread_id: str, ticker: str, select: bool) -> None:
        from graph.pipeline import get_graph

        graph = get_graph()
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph.aget_state(config)
        state = (snapshot.values if snapshot else {}) or {}
        signals = state.get("portfolio_signals") or []
        valid = [s["ticker"] for s in signals]
        selected = set(state.get("selected_tickers") or [])
        if select:
            selected.add(ticker)
        else:
            selected.discard(ticker)
        new_sel = [t for t in valid if t in selected]  # keep proposal order; drop unknowns
        await graph.aupdate_state(config, {"selected_tickers": new_sel})
        await self.present_approval(_run_summary(state, thread_id), signals, new_sel)

    async def execute_selected(self, thread_id: str) -> None:
        from graph.pipeline import get_graph

        graph = get_graph()
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph.aget_state(config)
        # Defect B: a closed run (risk fail/abort → ran to END) must NOT be resumed.
        if not snapshot.next:
            await self.notify(
                "⚠️ This run is already closed (risk fail/abort) — nothing to execute."
            )
            return
        state = (snapshot.values if snapshot else {}) or {}
        valid = [s["ticker"] for s in (state.get("portfolio_signals") or [])]
        selected = set(state.get("selected_tickers") or [])
        sel_list = [t for t in valid if t in selected]
        await graph.aupdate_state(
            config,
            {
                "approved": True,
                "selected_tickers": sel_list,
                "approval_note": f"approved {len(sel_list)} position(s)",
                "approved_at": _utcnow_iso(),
            },
        )
        await self.notify(f"✅ Executing selected: {', '.join(sel_list) if sel_list else 'none'}")
        await self._submit_or_defer(graph, config, thread_id)

    async def approve_all(self, thread_id: str) -> None:
        """Approve the ENTIRE basket as one unit (no per-position selection) and execute.

        For a systematic factor rebalance (e.g. the dollar- + sector-neutral GP book),
        cherry-picking names would break the neutrality it is built on, so it is approved
        whole. Selects every proposed position and resumes the graph through execute_node
        (which honors GP_DRY_RUN). A closed run (risk fail/abort) is not resumed."""
        from graph.pipeline import get_graph

        graph = get_graph()
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph.aget_state(config)
        if not snapshot.next:
            await self.notify(
                "⚠️ This run is already closed (risk fail/abort) — nothing to execute."
            )
            return
        state = (snapshot.values if snapshot else {}) or {}
        valid = [s["ticker"] for s in (state.get("portfolio_signals") or [])]
        await graph.aupdate_state(
            config,
            {
                "approved": True,
                "selected_tickers": valid,  # the WHOLE basket -- no cherry-picking
                "approval_note": f"approved entire basket ({len(valid)} positions)",
                "approved_at": _utcnow_iso(),
            },
        )
        await self.notify(f"✅ Approving entire basket: {len(valid)} position(s)")
        await self._submit_or_defer(graph, config, thread_id)

    async def cancel(self, thread_id: str) -> None:
        from graph.pipeline import get_graph

        graph = get_graph()
        config = {"configurable": {"thread_id": thread_id}}
        await graph.aupdate_state(config, {"approved": False, "approval_note": "cancelled"})
        await self.notify("✖️ Cancelled — no trades today.")

    async def _submit_or_defer(self, graph, config, thread_id: str) -> None:
        """Execution-mode dispatch (step B). market_on_open submits NOW (today's byte-equivalent
        path). For deferred modes (midday_market / market_on_close) submission is owned by the
        scheduled in-session job: submit now only if the operator approved at/after the job's fire
        time AND still in-window; defer with a notice if before; FAIL LOUD if the window/cutoff has
        passed (never silently skip, never fall back to a market order)."""
        from datetime import datetime, timezone

        from config.settings import get_settings
        from control.alerts import notify_alert
        from execution.mode import (
            CB_DEFER,
            CB_SUBMIT_NOW,
            approval_callback_action,
            deferred_fire_time_et,
            resolve_execution_mode,
        )

        s = get_settings()
        try:
            mode = resolve_execution_mode(s.execution_mode)
        except ValueError as e:
            await notify_alert(f"⚠️ Invalid EXECUTION_MODE — NOT submitting: {e}")
            return
        action, reason = approval_callback_action(mode, datetime.now(timezone.utc), s)
        if action == CB_SUBMIT_NOW:
            await self._resume_and_execute(graph, config, thread_id)
        elif action == CB_DEFER:
            await self.notify(
                f"🕒 Approval recorded ({mode}). Orders will be submitted by the scheduled job at "
                f"{deferred_fire_time_et(mode, s)} ET. {reason}"
            )
        else:  # CB_FAIL_LATE
            await notify_alert(
                f"⚠️ {mode}: submission window/cutoff has PASSED — rebalance NOT submitted "
                f"(no fallback order). {reason}. Approve earlier next time or change the mode."
            )

    async def resume_and_submit(self, thread_id: str) -> None:
        """Public entry for the DEFERRED scheduler job to drive execute_node on today's approved
        run (reuses the exact resume+alert path). The kill switch is re-checked inside execute_node,
        so a halt between approval and this deferred submission is honored automatically."""
        from graph.pipeline import get_graph

        graph = get_graph()
        config = {"configurable": {"thread_id": thread_id}}
        await self._resume_and_execute(graph, config, thread_id)

    async def _resume_and_execute(self, graph, config, thread_id: str) -> None:
        """Resume the graph (human_gate_node → execute_node). Automated path with no
        operator watching → a failure is ALERTED (never swallowed). The execution report
        is sent from inside execute_node once the resume reaches it."""
        from control.alerts import notify_alert

        try:
            async for event in graph.astream(None, config=config):
                node = list(event.keys())[0] if event else "?"
                log.info("[control] resumed %s: %s", thread_id, node)
        except Exception as e:
            log.error("[control] resume/execute failed: %s", e, exc_info=True)
            await notify_alert(f"⚠️ Execution error: {e}")

    # Optional: transports with a long-poll runtime (e.g. Telegram) override this.
    def build_app(self):
        """Return the transport's runtime application, or None if it has none."""
        return None


# ── registry + documented singleton ──────────────────────────────────────────

_CHANNEL: Optional[BaseControlChannel] = None
_lock = threading.Lock()


def _make(name: str) -> BaseControlChannel:
    name = (name or "telegram").lower()
    if name == "telegram":
        from connectors.telegram_connector import TelegramControlChannel

        return TelegramControlChannel()
    raise ValueError(f"unknown CONTROL_CHANNEL={name!r} (supported: telegram)")


def get_control_channel() -> BaseControlChannel:
    """Return the configured control channel (built on first use). scheduler.py and the
    graph use this instead of importing a transport directly."""
    global _CHANNEL
    if _CHANNEL is None:
        with _lock:
            if _CHANNEL is None:
                _CHANNEL = _make(get_settings().control_channel)
    return _CHANNEL


def set_control_channel(channel: Optional[BaseControlChannel]) -> None:
    """Inject a channel (DI / tests). None → rebuild from config on next use."""
    global _CHANNEL
    _CHANNEL = channel


def reset_control_channel() -> None:
    set_control_channel(None)


# ── sync bridge (for sync graph nodes) ────────────────────────────────────────


def _run_coro(coro) -> None:
    """Run an async coroutine to completion from synchronous code (LangGraph nodes are
    plain sync functions). Works whether or not a loop is already running on this thread."""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None

    if running is not None and running.is_running():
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


def send_report_sync(text: str) -> None:
    """Send an execution report from a sync node via the configured channel. Never raises
    into the node (a notification failure must not crash trading)."""
    try:
        _run_coro(get_control_channel().send_report(text))
    except Exception as e:  # noqa: BLE001
        log.error("[control] send_report_sync failed: %s", e)
