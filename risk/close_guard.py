"""
risk/close_guard.py — idempotency + circuit-breaker for the live close path.

Why this exists
---------------
The 60s live loop (scheduler.live_risk_loop) closes positions on stop-loss /
drawdown (risk.live_monitor) and on normal exits (risk.position_manager). Both
called ``broker.close_position(symbol)`` UNCONDITIONALLY every cycle. When a
close cannot complete — a broker-rejected short-sale flatten that comes back
canceled with 0 fill, or a phantom/stale position that never actually reduces —
the identical close was re-sent every minute forever (the runaway that produced
~49 near-identical BB orders in 40 minutes).

This adds the missing anti-stacking + backoff for closes, mirroring the daily
path's ``order_builder.drop_held_orders``:

  * idempotency  — skip a close when an order for that symbol is already resting
                   at the broker (don't stack a second flatten on the first).
  * circuit-breaker — after ``max_attempts`` consecutive closes on a name that
                   never clears, stop resubmitting and let the caller alert the
                   operator ONCE. A name whose position clears is forgotten
                   (``note_positions``), so a legitimate future close is allowed.

Design (obeys CLAUDE.md): additive, native types, DI. The live monitor uses the
process singleton (``get_close_guard``); the scheduler injects that same guard
into ``manage_exits`` so both close paths share one attempt budget. Callers that
inject nothing get a NullCloseGuard (allow-all) — so existing tests and any
one-shot caller behave exactly as before. Reset at the open via
``reset_close_guard`` (wired through ``live_monitor.reset_session``).
"""

from __future__ import annotations

import logging
import threading

from risk.config import get_risk_limits

log = logging.getLogger(__name__)


def _open_order_symbols(broker) -> set[str] | None:
    """Symbols with a resting order at the broker, or None when it can't be
    determined (broker lacks the method or the call fails) → callers fail OPEN
    (allow the close) rather than wedge on an unknowable state."""
    getter = getattr(broker, "get_open_orders", None)
    if getter is None:
        return None
    try:
        return {getattr(o, "symbol", None) for o in getter()} - {None}
    except Exception as e:  # pragma: no cover - defensive
        log.warning("[close_guard] get_open_orders failed (%s) — allowing close", e)
        return None


class CloseGuard:
    """Per-symbol close idempotency + attempt circuit-breaker."""

    def __init__(self, max_attempts: int | None = None) -> None:
        self._max = max_attempts
        self._attempts: dict[str, int] = {}
        self._tripped: set[str] = set()

    @property
    def max_attempts(self) -> int:
        # Read lazily from limits so an env override is honored without wiring.
        return self._max if self._max is not None else get_risk_limits().live_close_max_attempts

    def note_positions(self, present: set) -> None:
        """Forget any tracked symbol no longer held — its close either landed or
        the name is gone, so a future close should start from a clean slate."""
        present = {s for s in present if s is not None}
        for sym in list(self._attempts):
            if sym not in present:
                self._attempts.pop(sym, None)
                self._tripped.discard(sym)

    def allow_close(self, broker, symbol: str) -> tuple[bool, str]:
        """(allowed, reason). Blocks when the breaker has tripped for this name,
        or when a close order is already resting for it at the broker."""
        if symbol in self._tripped:
            return False, f"circuit-breaker tripped ({self.max_attempts} attempts)"
        open_syms = _open_order_symbols(broker)
        if open_syms is not None and symbol in open_syms:
            return False, "close order already open"
        return True, ""

    def record_close(self, symbol: str) -> bool:
        """Record that a close was just submitted for ``symbol``. Returns True on
        the single cycle where this attempt trips the breaker (so the caller
        alerts exactly once)."""
        n = self._attempts.get(symbol, 0) + 1
        self._attempts[symbol] = n
        if n >= self.max_attempts and symbol not in self._tripped:
            self._tripped.add(symbol)
            log.error(
                "[close_guard] %s: %d consecutive closes did not clear — circuit-breaker "
                "TRIPPED, no further resubmits this session",
                symbol,
                n,
            )
            return True
        return False

    def is_tripped(self, symbol: str) -> bool:
        return symbol in self._tripped


class NullCloseGuard(CloseGuard):
    """Allow-all guard (no idempotency, no breaker) for injected/one-shot callers
    that opt out — preserves pre-fix behavior exactly."""

    def allow_close(self, broker, symbol: str) -> tuple[bool, str]:
        return True, ""

    def record_close(self, symbol: str) -> bool:
        return False

    def note_positions(self, present: set) -> None:
        return None


# ── process singleton (shared by the live monitor and the scheduler) ────────────
_guard: CloseGuard | None = None
_lock = threading.Lock()


def get_close_guard() -> CloseGuard:
    global _guard
    if _guard is None:
        with _lock:
            if _guard is None:
                _guard = CloseGuard()
    return _guard


def reset_close_guard() -> None:
    """Drop all attempt/breaker state (called at the open via reset_session)."""
    global _guard
    _guard = None
