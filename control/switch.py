"""control/switch.py — global kill switch (Redis-backed active/inactive flag).

A transport-agnostic control plane: any surface (Telegram today, a UI tomorrow) flips
ONE Redis flag, and every engine-side entry point checks `is_active()` before starting
NEW automated activity. It NEVER touches open orders or positions — halting only prevents
NEW runs / loops / orders from starting; existing broker state is left exactly as-is.

State doc stored under the configured key (native / JSON-safe):
    {"active": bool, "reason": str, "changed_at": <ISO-8601 str>}
Absent key → active (the default; the bot has never been halted).

Fail mode (deliberate, documented)
----------------------------------
A kill switch must NOT keep trading when it cannot confirm its own state. So on ANY
error reaching Redis:
  * `is_active()`  → logs at ERROR and returns **False** (fail-CLOSED = stand down). It
    never silently returns True on an unreachable control plane.
  * `get_state()`  → returns `{"active": False, "available": False, "error": ...}` so a
    caller/UI can distinguish "deliberately halted" from "control plane down".
  * `halt()` / `resume()` → raise `ControlUnavailable` so the operator is told the write
    did NOT persist (rather than a false "done").

DI: `KillSwitch` accepts an injected client (any object exposing `get`/`set`) for tests;
production builds a real `redis` client from `settings.redis_url`. `get_switch()` is the
documented shared singleton (like `get_broker` / `get_journal`).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from config.settings import get_settings

log = logging.getLogger(__name__)


class ControlUnavailable(RuntimeError):
    """Raised when the control plane (Redis) cannot be reached for a state WRITE, so the
    operator learns the halt/resume did not persist instead of getting a false success."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitch:
    """Redis-backed active/inactive flag. Inject `client` (get/set) for tests; otherwise
    a redis client is built lazily from `settings.redis_url`."""

    def __init__(self, client: Optional[object] = None, key: Optional[str] = None) -> None:
        self._client = client
        self._key = key or get_settings().control_redis_key

    def _redis(self):
        if self._client is None:
            import redis  # lazy: keep this module importable without a live Redis

            self._client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
        return self._client

    # ── reads (fail CLOSED) ───────────────────────────────────────────────────
    def is_active(self) -> bool:
        """True when the bot may start new activity. Default True when no flag is set.
        On ANY Redis error → fail CLOSED: log at ERROR and return False (never silently
        True)."""
        try:
            raw = self._redis().get(self._key)
        except Exception as e:  # noqa: BLE001 — unreachable control plane → stand down
            log.error("[control] kill switch unreachable — failing CLOSED (halted): %s", e)
            return False
        if raw is None:
            return True  # never halted → active by default
        try:
            return bool(json.loads(raw).get("active", True))
        except (ValueError, TypeError):
            log.warning("[control] malformed switch value %r — treating as active", raw)
            return True

    def get_state(self) -> dict:
        """`{active, reason, changed_at}` (all JSON-safe native types), plus `available`
        (and `error` when the control plane is unreachable) so callers can tell a
        deliberate halt from a Redis outage."""
        try:
            raw = self._redis().get(self._key)
        except Exception as e:  # noqa: BLE001
            log.error("[control] get_state — control plane unreachable: %s", e)
            return {
                "active": False,
                "reason": "",
                "changed_at": None,
                "available": False,
                "error": str(e),
            }
        if raw is None:
            return {"active": True, "reason": "", "changed_at": None, "available": True}
        try:
            doc = json.loads(raw)
        except (ValueError, TypeError):
            return {"active": True, "reason": "", "changed_at": None, "available": True}
        return {
            "active": bool(doc.get("active", True)),
            "reason": str(doc.get("reason", "")),
            "changed_at": doc.get("changed_at"),
            "available": True,
        }

    # ── writes (surface failures) ─────────────────────────────────────────────
    def _write(self, active: bool, reason: str) -> dict:
        doc = {"active": bool(active), "reason": str(reason or ""), "changed_at": _now_iso()}
        try:
            self._redis().set(self._key, json.dumps(doc))
        except Exception as e:  # noqa: BLE001 — surface, never a false success
            log.error("[control] failed to persist switch state: %s", e)
            raise ControlUnavailable(str(e)) from e
        log.warning(
            "[control] kill switch → %s (reason=%r)", "ACTIVE" if active else "HALTED", reason
        )
        return dict(doc)

    def halt(self, reason: str = "") -> dict:
        """Deactivate: block NEW runs / loops / orders. Open positions and orders are
        left untouched. Returns the new state; raises ControlUnavailable if not persisted."""
        return self._write(False, reason)

    def resume(self) -> dict:
        """Re-activate. Raises ControlUnavailable if the write does not persist."""
        return self._write(True, "")


# ── documented shared singleton + module-level convenience API ────────────────

_SWITCH: Optional[KillSwitch] = None


def get_switch() -> KillSwitch:
    """Return the shared KillSwitch, building it on first use (documented singleton,
    like get_broker / get_journal). Tests may set `control.switch._SWITCH` to inject a
    fake-Redis-backed switch."""
    global _SWITCH
    if _SWITCH is None:
        _SWITCH = KillSwitch()
    return _SWITCH


def is_active() -> bool:
    return get_switch().is_active()


def halt(reason: str = "") -> dict:
    return get_switch().halt(reason)


def resume() -> dict:
    return get_switch().resume()


def get_state() -> dict:
    return get_switch().get_state()
