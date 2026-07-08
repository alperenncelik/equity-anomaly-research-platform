"""risk/rolling_drawdown.py -- account-level rolling high-water-mark drawdown guard.

Tracks the peak account equity ever seen (high-water-mark) and the peak-to-trough
decline from it. State ({hwm, halted, reason, changed_at}) is persisted to a small JSON
file (on the /app/data volume in production) so a process restart NEVER resets the HWM
or clears a halt -- the drawdown is measured against the true rolling peak, not the
equity at the last restart.

Used by risk/live_monitor.py: each 60s cycle updates the HWM and, on a decline past the
limit, HALTS further GP rebalances until an operator /resume. This is the correct
drawdown control for the monthly-rotating GP factor book (the pre-trade static-hold
estimate is exempted for gp; see risk/config.py).

DI: `RollingDrawdownGuard(path=...)` takes an explicit state path (tests use a temp
file); `get_rolling_dd_guard()` is the documented shared singleton (like get_close_guard
/ get_switch). Mirrors the fail-safe style of the other risk guards: a persistence error
is logged, never raised into the 60s loop.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from config.settings import get_settings

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RollingDrawdownGuard:
    """Persistent high-water-mark + halted flag. `update(equity)` bumps the HWM
    (monotone) and returns (hwm, drawdown); `halt()/resume()/is_halted()` gate GP
    rebalances. All numbers are native floats (JSON-safe)."""

    def __init__(self, path: Optional[str] = None) -> None:
        self._path = path or get_settings().risk_rolling_dd_state_path
        self._state = self._load()

    def _load(self) -> dict:
        try:
            with open(self._path) as f:
                doc = json.load(f)
            return {
                "hwm": (float(doc["hwm"]) if doc.get("hwm") is not None else None),
                "halted": bool(doc.get("halted", False)),
                "reason": str(doc.get("reason", "")),
                "changed_at": doc.get("changed_at"),
            }
        except (OSError, ValueError, KeyError, TypeError):
            return {"hwm": None, "halted": False, "reason": "", "changed_at": None}

    def _save(self) -> None:
        try:
            d = os.path.dirname(self._path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self._path, "w") as f:
                json.dump(self._state, f)
        except OSError as e:  # persistence failure must never crash the risk loop
            log.error("[rolling_dd] could not persist state to %s: %s", self._path, e)

    def update(self, equity: float) -> tuple[float, float]:
        """Bump the HWM to max(HWM, equity) and return (hwm, peak-to-trough drawdown).
        Drawdown is 0 at a fresh high; never negative."""
        eq = float(equity)
        hwm = self._state.get("hwm")
        if hwm is None or eq > hwm:
            hwm = eq
            self._state["hwm"] = hwm
            self._save()
        dd = (hwm - eq) / hwm if hwm else 0.0
        return float(hwm), float(max(dd, 0.0))

    def is_halted(self) -> bool:
        return bool(self._state.get("halted"))

    def halt(self, reason: str = "") -> None:
        self._state["halted"] = True
        self._state["reason"] = str(reason or "")
        self._state["changed_at"] = _now_iso()
        self._save()
        log.error("[rolling_dd] HALTED (reason=%r)", reason)

    def resume(self) -> None:
        was = self._state.get("halted")
        self._state["halted"] = False
        self._state["reason"] = ""
        self._state["changed_at"] = _now_iso()
        self._save()
        if was:
            log.warning("[rolling_dd] halt cleared by resume")

    def state(self) -> dict:
        return dict(self._state)


# ── documented shared singleton ───────────────────────────────────────────────
_GUARD: Optional[RollingDrawdownGuard] = None


def get_rolling_dd_guard() -> RollingDrawdownGuard:
    """Return the process-wide guard, building it on first use (documented singleton).
    Tests inject via set_rolling_dd_guard / reset_rolling_dd_guard."""
    global _GUARD
    if _GUARD is None:
        _GUARD = RollingDrawdownGuard()
    return _GUARD


def set_rolling_dd_guard(guard: Optional[RollingDrawdownGuard]) -> None:
    global _GUARD
    _GUARD = guard


def reset_rolling_dd_guard() -> None:
    """Drop the singleton so the next get_* rebuilds it from the state file (used by
    tests to simulate a process restart)."""
    set_rolling_dd_guard(None)
