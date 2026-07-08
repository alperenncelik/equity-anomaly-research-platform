"""
risk/position_manager.py — automatic position exits (additive).

The daily pipeline OPENS positions; the live monitor only closes on stop-loss /
hard-drawdown breach. This module adds the two missing *normal* exits:

  1. Pairs mean-reversion exit — when an open pair's spread has reverted to
     within PAIRS_Z_EXIT of its mean, close BOTH legs (profit realization).
  2. PEAD holding-period exit — close PEAD names held longer than
     PEAD_MAX_HOLD_DAYS (post-earnings drift has decayed).

Design (obeys CLAUDE.md): additive, no pipeline-topology change. Dependencies are
injected (broker, market_data, journal); the z-score is recomputed by REUSING
strategies.pairs_trading helpers over the same config-driven windows. The
function is SYNC and side-effecting (broker closes + journal records) but does
NOT send Telegram itself — it returns the alert strings so the (async) caller
sends them, which keeps it network-free and unit-testable.

Safety: idempotent and safe to run every 60s (already-closed positions simply
aren't in the broker's position list next cycle). On ANY data error (can't
compute z, can't parse a date) the position is LEFT OPEN and logged — we never
close on uncertainty. Every item is wrapped, and the whole function is wrapped,
so it can never crash the caller's loop. All returned numbers are native floats.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from config.settings import get_settings
from risk.close_guard import CloseGuard, NullCloseGuard
from risk.pairs_rules import pairs_exit_reason
from strategies.pairs_trading import (
    COINT_P_THRESHOLD,
    _cointegration_pvalue,
    _hedge_ratio_and_spread,
    _spread_zscore,
)

log = logging.getLogger(__name__)


def _cancel_resting_orders(broker, symbol: str) -> None:
    """Cancel resting orders on `symbol` BEFORE its flatten, so the flatten is never
    canceled by cleanup. Per-symbol only — an account-wide cancel would kill the
    flatten (and, across legs/names, each other's). No-op when the broker lacks the
    per-symbol primitive (fail-safe); never raises."""
    fn = getattr(broker, "cancel_orders_for", None)
    if fn is None:
        return
    try:
        fn(symbol)
    except Exception as e:  # cleanup must never block the flatten
        log.warning("[exits] cancel_orders_for(%s) failed (non-fatal): %s", symbol, e)


# Closing-side state of an open position is derived, never assumed.


def _position_meta(p) -> tuple[Optional[str], float, bool]:
    """(symbol, abs_qty, is_long) from a broker position object."""
    symbol = getattr(p, "symbol", None)
    try:
        qty = float(getattr(p, "qty", 0) or 0)
    except (TypeError, ValueError):
        qty = 0.0
    side = getattr(p, "side", None)
    if side is not None:
        is_long = str(getattr(side, "value", side)).lower().endswith("long")
    else:
        is_long = qty >= 0
    return symbol, abs(qty), is_long


def _close(
    broker,
    journal,
    position,
    strategy_tag: str,
    today: str,
    reason: str,
    alerts: list[str],
    guard: CloseGuard,
) -> bool:
    """Close one leg at market, cancel-safe, and record the close in the journal.

    Returns True if the close was submitted, False if the CloseGuard suppressed
    it (a resubmit already resting, or the circuit-breaker tripped)."""
    symbol, qty, is_long = _position_meta(position)
    allowed, why = guard.allow_close(broker, symbol)
    if not allowed:
        log.info("[exits] close of %s suppressed — %s", symbol, why)
        return False
    # Clear THIS name's resting orders BEFORE the flatten. The old manage_exits ran
    # an account-wide cancel_all_orders() AFTER the closes, which cancelled the very
    # flattens it had just submitted (and, per leg, each other's). Per-symbol +
    # before-close: a flatten is never canceled by its own cleanup.
    _cancel_resting_orders(broker, symbol)
    broker.close_position(symbol)
    if guard.record_close(symbol):  # just tripped the breaker → alert once
        alerts.append(
            f"🚫 Circuit-breaker: {symbol} close did not clear after "
            f"{guard.max_attempts} attempts — no further auto-close this session."
        )
    close_side = "sell" if is_long else "buy"  # opposite of the open
    order = {
        "ticker": symbol,
        "side": close_side,
        "qty": int(qty),
        "order_type": "market",
        "limit_price": None,
        "strategy_tag": strategy_tag,
    }
    try:
        journal.record(
            order,
            {"ticker": symbol, "filled": False, "order_id": None, "error": None},
            run_date=today,
            regime=None,
        )
    except Exception as e:  # journaling must never block the close
        log.warning("[exits] could not journal close of %s: %s", symbol, e)
    alerts.append(f"🔚 Closed {symbol} — {reason}")
    log.info("[exits] closed %s [%s] — %s", symbol, strategy_tag, reason)
    return True


def manage_exits(
    broker,
    market_data=None,
    journal=None,
    *,
    settings=None,
    today: str | None = None,
    close_guard: CloseGuard | None = None,
) -> dict:
    """
    Inspect open broker positions and apply mean-reversion (pairs) and
    holding-period (PEAD) exits. Returns a JSON-safe report:
        {"closed_pairs": [...], "closed_pead": [...], "alerts": [...]}
    Never raises.

    close_guard: shared idempotency/circuit-breaker for the live close path. The
    scheduler injects the process singleton so this and the stop-loss monitor
    share one attempt budget; when omitted, an allow-all NullCloseGuard is used
    (identical to the pre-fix behavior — safe for one-shot/test callers).
    """
    report = {"closed_pairs": [], "closed_pead": [], "alerts": []}
    guard = close_guard if close_guard is not None else NullCloseGuard()
    try:
        settings = settings or get_settings()
        if market_data is None:
            from connectors.market_data import get_market_data_service

            market_data = get_market_data_service()
        if journal is None:
            from analytics.trade_journal import get_journal

            journal = get_journal()
        today = today or date.today().isoformat()

        positions = broker.get_positions()
        if not positions:
            guard.note_positions(set())
            return report
        # Forget close-attempt state for any name that has cleared since last cycle.
        guard.note_positions({_position_meta(p)[0] for p in positions})

        # Map held symbols → most-recent strategy_tag, and PEAD entry dates, from
        # the journal (source of truth for which strategy a name belongs to).
        tag_by_ticker: dict[str, str] = {}
        pead_open_date: dict[str, str] = {}
        for t in journal.all_trades():
            tk, tag = t.get("ticker"), t.get("strategy_tag")
            if tk and tag:
                tag_by_ticker[tk] = tag  # rows are id-ordered → latest wins
            if tk and (tag or "").split(":")[0] == "pead" and t.get("run_date"):
                rd = t["run_date"]
                if tk not in pead_open_date or rd < pead_open_date[tk]:
                    pead_open_date[tk] = rd  # earliest open date

        pair_legs: dict[str, dict] = {}
        pead_held: dict[str, object] = {}
        for p in positions:
            symbol, _, _ = _position_meta(p)
            tag = tag_by_ticker.get(symbol)
            if not tag:
                log.info("[exits] %s not found in journal — skipping exit mgmt", symbol)
                continue
            strat, _, pid = tag.partition(":")
            if strat == "pairs" and pid:
                pair_legs.setdefault(pid, {})[symbol] = p
            elif strat == "pead":
                pead_held[symbol] = p

        _manage_pairs(broker, market_data, journal, settings, today, pair_legs, report, guard)
        _manage_pead(broker, journal, settings, today, pead_held, pead_open_date, report, guard)
        # NOTE: no account-wide cancel_all_orders() here. It used to run AFTER the
        # closes and cancelled the just-submitted flattens. Resting orders are now
        # cleared per-symbol BEFORE each flatten in _close (never after).
    except Exception as e:  # absolute backstop — exits must never crash the loop
        log.error("[exits] manage_exits failed (non-fatal): %s", e, exc_info=True)
    return report


def _manage_pairs(broker, market_data, journal, settings, today, pair_legs, report, guard) -> None:
    for pid, legs in pair_legs.items():
        try:
            leg_a, leg_b = pid.split("-", 1)
            a = market_data.get_closes(leg_a, lookback_days=settings.pairs_formation_days)
            b = market_data.get_closes(leg_b, lookback_days=settings.pairs_formation_days)
            n = min(len(a), len(b))
            if n < settings.pairs_min_observations:
                log.warning(
                    "[exits] pair %s only %d closes (<%d) — leaving OPEN",
                    pid,
                    n,
                    settings.pairs_min_observations,
                )
                continue
            _, spread = _hedge_ratio_and_spread(a[-n:], b[-n:])
            z = _spread_zscore(spread, window=settings.pairs_zscore_days)
            # Re-validate cointegration on the same formation window (UNKNOWN→None,
            # which never forces an exit). Reuses the strategy's coint p-value.
            coint_p = _cointegration_pvalue(a[-n:], b[-n:])
        except Exception as e:
            # Data error → never close on uncertainty.
            log.warning("[exits] pair %s z recompute failed (%s) — leaving OPEN", pid, e)
            continue

        # Same decision the backtest uses (single source of truth). hold_days/max_hold
        # are None here — the live pairs book has no age-based exit; mean_reversion,
        # stop_loss and cointegration_break all apply each cycle.
        reason = pairs_exit_reason(
            z=z,
            coint_p=coint_p,
            hold_days=None,
            z_exit=settings.pairs_z_exit,
            z_stop=settings.pairs_z_stop,
            coint_threshold=COINT_P_THRESHOLD,
            max_hold=None,
        )
        if reason:
            detail = {
                "mean_reversion": f"pair {pid} reverted (z={float(z):.2f} ≤ {settings.pairs_z_exit})",
                "stop_loss": f"pair {pid} spread blew out (z={float(z):.2f} ≥ "
                f"{settings.pairs_z_stop}) — stop-loss",
                "cointegration_break": f"pair {pid} cointegration broke "
                f"(p={float(coint_p):.3f} > {COINT_P_THRESHOLD})",
            }.get(reason, f"pair {pid} exit ({reason})")
            # Evaluate every leg (no short-circuit) so both close when allowed.
            closed = [
                _close(
                    broker,
                    journal,
                    position,
                    f"pairs:{pid}",
                    today,
                    detail,
                    report["alerts"],
                    guard,
                )
                for symbol, position in legs.items()
            ]
            if any(closed):
                report["closed_pairs"].append(pid)


def _manage_pead(
    broker, journal, settings, today, pead_held, pead_open_date, report, guard
) -> None:
    import numpy as np

    for symbol, position in pead_held.items():
        try:
            opened = pead_open_date.get(symbol)
            if not opened:
                log.info("[exits] PEAD %s has no journal open date — leaving OPEN", symbol)
                continue
            age = int(np.busday_count(opened, today))  # trading (weekday) days held
        except Exception as e:
            log.warning("[exits] PEAD %s age calc failed (%s) — leaving OPEN", symbol, e)
            continue

        if age >= settings.pead_max_hold_days:
            if _close(
                broker,
                journal,
                position,
                "pead",
                today,
                f"PEAD held {age} trading days (≥ {settings.pead_max_hold_days})",
                report["alerts"],
                guard,
            ):
                report["closed_pead"].append(symbol)
