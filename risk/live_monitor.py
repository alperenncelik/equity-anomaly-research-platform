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
import math

from analytics.trade_journal import get_journal
from connectors.brokers import get_broker
from control.channel import get_control_channel
from risk.close_guard import get_close_guard, reset_close_guard
from risk.config import get_risk_limits
from risk.rolling_drawdown import get_rolling_dd_guard

log = logging.getLogger(__name__)

# Intraday hard limits now live in risk.config.RiskLimits (env-driven; defaults
# are the previous 3% intraday / 8% per-position / no-liquidate values).

# Session-start equity, set on first call of the day
_session_start_equity: float | None = None

# Symbols we have already flagged as bad-data this session (alert once, not every
# 60s cycle). Cleared by reset_session() at the open.
_bad_data_alerted: set[str] = set()

# Symbols we have already noted as stop-exempt this session (log once, not every
# 60s cycle a gp name sits past the per-name stop). Cleared by reset_session().
_stop_exempt_noted: set[str] = set()


def _plausible_unrealized_pct(value, limits) -> bool:
    """True when a position's unrealised P&L fraction looks like real market data.

    A non-finite value, or a loss worse than -live_max_plausible_loss_pct (a cash
    long cannot lose > 100%; a feed showing ~-100% is a phantom/stale price on a
    halted or delisted name), is corrupt data — we must NOT auto-close on it."""
    if value is None or not math.isfinite(value):
        return False
    return value > -limits.live_max_plausible_loss_pct


def _strategy_by_symbol(symbols) -> dict[str, str]:
    """Map held symbols -> owning strategy ("gp"/"pead"/"pairs"/...) via the trade
    journal's strategy_tag (the same source of truth position_manager uses for exits).

    Best-effort: on ANY journal error return {} so the per-name stop stays fully active
    -- an unresolved name keeps its stop; only a POSITIVELY non-governed name (gp) is
    exempted. Called only when at least one position has breached the stop."""
    wanted = {s for s in symbols if s}
    if not wanted:
        return {}
    try:
        tag_by_ticker: dict[str, str] = {}
        for t in get_journal().all_trades():
            tk, tag = t.get("ticker"), t.get("strategy_tag")
            if tk in wanted and tag:
                tag_by_ticker[tk] = tag  # rows are id-ordered -> latest wins
        return {tk: tag.partition(":")[0] for tk, tag in tag_by_ticker.items()}
    except Exception as e:  # noqa: BLE001 -- resolution must never crash the risk loop
        log.warning("[live_risk] strategy resolution failed (per-name stops stay ON): %s", e)
        return {}


def _note_stop_exempt(symbol: str, strategy: str, unrealized_pct: float) -> None:
    """A held name breached the per-name stop but its strategy is EXEMPT from it (gp --
    a ~50-name dollar/sector-neutral monthly factor book, governed by the rolling HWM
    drawdown monitor + monthly rebalance, not per-name stops). Leave it OPEN; log ONCE
    per session (no per-cycle spam, no operator alert -- this is by design, not an
    incident)."""
    if symbol in _stop_exempt_noted:
        return
    _stop_exempt_noted.add(symbol)
    log.info(
        "[live_risk] %s unrealised %.2f%% past the per-name stop, but strategy '%s' is "
        "EXEMPT (rolling HWM drawdown monitor + monthly rebalance govern it) -- left OPEN.",
        symbol,
        unrealized_pct * 100.0,
        strategy,
    )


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

    # ── Portfolio-level intraday (session) drawdown check ─────────────────────
    drawdown = (_session_start_equity - equity) / _session_start_equity
    if drawdown >= limits.intraday_loss_limit:
        await _handle_portfolio_breach(drawdown, equity)
        return  # already acted; skip per-position checks this cycle

    # ── Rolling high-water-mark drawdown check (account-level, persists across ──
    #    restarts; halts GP rebalances on breach). Independent of the session
    #    baseline above -- it measures decline from the all-time equity peak.
    guard = get_rolling_dd_guard()
    hwm, rolling_dd = guard.update(equity)
    if rolling_dd >= limits.rolling_drawdown_limit and not guard.is_halted():
        await _handle_rolling_drawdown_breach(rolling_dd, equity, hwm, guard)
        return  # already acted; skip per-position checks this cycle

    # ── Per-position stop-loss check ──────────────────────────────────────────
    positions = broker.get_positions()
    # Reset the close-attempt budget for any name that has cleared since last cycle.
    get_close_guard().note_positions({getattr(p, "symbol", None) for p in positions})
    breaching: list[tuple[object, float]] = []
    for p in positions:
        try:
            unrealized_pct = float(p.unrealized_plpc)  # Alpaca gives this as a fraction
        except (AttributeError, ValueError, TypeError):
            continue

        # ── Data-sanity gate: never act on an implausible/corrupt datum ───────
        if not _plausible_unrealized_pct(unrealized_pct, limits):
            await _flag_bad_data(getattr(p, "symbol", "?"), unrealized_pct)
            continue

        if unrealized_pct <= -limits.single_position_stop:
            breaching.append((p, unrealized_pct))

    # Resolve the owning strategy ONLY for names that actually breached (no journal
    # I/O on the common no-breach cycle). A name POSITIVELY tagged with a strategy the
    # per-name stop does NOT govern (the monthly-rotating gp factor book) is EXEMPT --
    # left open, governed instead by the rolling HWM drawdown monitor + monthly
    # rebalance. An unresolved name keeps the stop (fail-safe).
    strat_by_symbol = _strategy_by_symbol([getattr(p, "symbol", None) for p, _ in breaching])
    for p, unrealized_pct in breaching:
        strat = strat_by_symbol.get(getattr(p, "symbol", None))
        if strat is not None and strat not in limits.single_position_stop_strategies:
            _note_stop_exempt(getattr(p, "symbol", "?"), strat, unrealized_pct)
            continue
        await _handle_position_stop(p, unrealized_pct)


# ── Breach handlers ───────────────────────────────────────────────────────────


def _cancel_resting_orders(broker, symbol: str) -> None:
    """Cancel resting orders on `symbol` BEFORE its flatten, so the flatten is
    never canceled by cleanup. Per-symbol only — an account-wide cancel would kill
    the flatten (and, with several names closing in one cycle, each other's). No-op
    when the broker lacks the per-symbol primitive (fail-safe); never raises."""
    fn = getattr(broker, "cancel_orders_for", None)
    if fn is None:
        return
    try:
        fn(symbol)
    except Exception as e:  # cleanup must never block the flatten
        log.warning("[live_risk] cancel_orders_for(%s) failed (non-fatal): %s", symbol, e)


def _position_cleared(broker, symbol: str) -> bool:
    """True only if `symbol` is no longer among the broker's open positions after a
    close was submitted. On any error, return False — we never CLAIM a close cleared
    when it cannot be confirmed (truthful messaging)."""
    try:
        held = {getattr(p, "symbol", None) for p in broker.get_positions()}
    except Exception as e:
        log.warning("[live_risk] could not confirm %s cleared: %s", symbol, e)
        return False
    return symbol not in held


async def _safe_notify(text: str) -> None:
    """Send an operator notification; a delivery failure is logged, never raised (it
    must not crash the risk loop nor be misreported as a trading failure)."""
    try:
        await get_control_channel().notify(text)
    except Exception as e:  # noqa: BLE001 — notifications must not crash the loop
        log.error("[live_risk] notify failed (non-fatal): %s", e)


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


async def _handle_rolling_drawdown_breach(
    drawdown: float, equity: float, hwm: float, guard
) -> None:
    """Rolling high-water-mark drawdown breached -- cancel open orders, HALT further GP
    rebalances (persisted; cleared by an operator /resume), alert, and optionally
    liquidate. Mirrors _handle_portfolio_breach: no auto-liquidation unless configured."""
    limits = get_risk_limits()
    broker = get_broker()
    cancelled = broker.cancel_all_orders()
    guard.halt(f"rolling drawdown {drawdown:.2%} from HWM ${hwm:,.0f}")
    msg = (
        f"🚨 **ROLLING DRAWDOWN BREACH** 🚨\n"
        f"Book down {drawdown:.2%} from high-water-mark ${hwm:,.0f} (equity ${equity:,.0f}) "
        f"≥ {limits.rolling_drawdown_limit:.0%}\n"
        f"Cancelled {cancelled} open order(s). GP rebalances HALTED — manual review; "
        f"/resume_gp to re-enable (a global /resume will NOT clear this)."
    )
    if limits.rolling_dd_liquidate:
        closed = broker.liquidate_all()
        msg += f"\nLiquidated {closed} position(s)."
    else:
        msg += "\nPositions left open — no auto-liquidation."
    log.error("[live_risk] %s", msg.replace("\n", " "))
    await get_control_channel().notify(msg)


async def _handle_position_stop(position, unrealized_pct: float) -> None:
    """Single-position stop-loss hit — close that position and alert.

    Guarded by the shared CloseGuard: a name whose close is already resting, or
    whose close has failed to clear ``live_close_max_attempts`` times, is NOT
    re-sent — that unbounded resubmission is what caused the runaway."""
    broker = get_broker()
    guard = get_close_guard()
    symbol = position.symbol

    allowed, reason = guard.allow_close(broker, symbol)
    if not allowed:
        log.info("[live_risk] stop on %s suppressed — %s", symbol, reason)
        return

    # ── Broker action, isolated: a notify failure must never be misreported as a
    #    close failure. Clear THIS name's resting orders BEFORE the flatten (the old
    #    close-then-cancel_all order canceled the flatten itself). ──
    try:
        _cancel_resting_orders(broker, symbol)
        broker.close_position(symbol)
    except Exception as e:
        log.error("[live_risk] Failed to submit close for %s on stop: %s", symbol, e)
        await _safe_notify(f"⚠️ Stop-loss on {symbol}: close order FAILED to submit: {e}")
        return

    just_tripped = guard.record_close(symbol)

    # ── Truthful wording: only claim "closed" when the position ACTUALLY cleared;
    #    otherwise report it as submitted-not-yet-confirmed and let the CloseGuard
    #    circuit-breaker handle a flatten that never clears. ──
    cleared = _position_cleared(broker, symbol)
    head = (
        f"🛑 **STOP-LOSS** {symbol}\n"
        f"Unrealised {unrealized_pct:.2%} ≤ -{get_risk_limits().single_position_stop:.0%}\n"
    )
    body = (
        "Position closed at market."
        if cleared
        else (
            "Close SUBMITTED at market — not yet confirmed (position still open; the "
            "circuit-breaker will stop retrying if it never clears)."
        )
    )
    log.warning("[live_risk] %s", (head + body).replace("\n", " "))
    await _safe_notify(head + body)
    if just_tripped:
        await _safe_notify(
            f"🚫 **CIRCUIT-BREAKER** {symbol}\n"
            f"{guard.max_attempts} consecutive closes did not clear the position "
            f"(likely a rejected/un-fillable flatten). No further auto-close this "
            f"session — manual review needed."
        )


async def _flag_bad_data(symbol: str, unrealized_pct: float) -> None:
    """A position reported an implausible unrealised P&L (corrupt/stale feed).
    Leave it OPEN and alert the operator ONCE per session for manual review —
    auto-closing on bad data is exactly what caused the runaway."""
    if symbol in _bad_data_alerted:
        return
    _bad_data_alerted.add(symbol)
    msg = (
        f"⚠️ **BAD DATA** {symbol}\n"
        f"Unrealised P&L reported as {unrealized_pct:.2%} — implausible; treating as a "
        f"stale/phantom price. Position left OPEN, no auto-close. Manual review needed."
    )
    log.error("[live_risk] %s", msg.replace("\n", " "))
    await get_control_channel().notify(msg)


def reset_session() -> None:
    """Call at market open to reset the session-start equity baseline."""
    global _session_start_equity
    _session_start_equity = None
    _bad_data_alerted.clear()
    _stop_exempt_noted.clear()
    reset_close_guard()
    log.info("[live_risk] Session baseline reset")
