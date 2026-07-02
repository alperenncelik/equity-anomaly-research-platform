"""control/store.py — small Redis-backed control store for liveness heartbeats.

Loops/jobs write a "last tick" timestamp here each cycle; the health check reads them to
tell whether a loop is alive or wedged. Same Redis (settings.redis_url) the kill switch
and the graph checkpointer use — one control plane.

Writes are BEST-EFFORT (record_heartbeat never raises) so a transient Redis blip can't
kill a live loop; reads/ping SURFACE errors so health reports "unavailable" honestly
(never a fabricated OK). DI: ControlStore takes an injected client for tests; get_store()
is the documented singleton.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from config.settings import get_settings

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ControlStore:
    def __init__(self, client: Optional[object] = None) -> None:
        self._client = client

    def _redis(self):
        if self._client is None:
            import redis  # lazy: keep importable without a live Redis

            self._client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
        return self._client

    def _key(self, name: str) -> str:
        return f"{get_settings().control_heartbeat_prefix}{name}"

    def ping(self) -> bool:
        """True iff Redis answers PING. Raises on an unreachable store (health surfaces it)."""
        return bool(self._redis().ping())

    def record_heartbeat(self, name: str, ts: Optional[str] = None) -> bool:
        """Write a UTC-ISO 'last tick' for `name`. BEST-EFFORT — logs and returns False on
        any Redis error (a heartbeat write must never crash the loop it monitors)."""
        try:
            self._redis().set(self._key(name), ts or _now_iso())
            return True
        except Exception as e:  # noqa: BLE001 — never propagate into the live loop
            log.warning("[control] heartbeat write failed for %r: %s", name, e)
            return False

    def read_heartbeat(self, name: str) -> Optional[str]:
        """Return the stored UTC-ISO tick for `name`, or None if never written. Raises on
        an unreachable store so health can report it unavailable (no fabricated value)."""
        return self._redis().get(self._key(name))


_STORE: Optional[ControlStore] = None


def get_store() -> ControlStore:
    """Shared ControlStore singleton (documented hidden state). Tests may set
    `control.store._STORE` to inject a fake-Redis-backed store."""
    global _STORE
    if _STORE is None:
        _STORE = ControlStore()
    return _STORE


def record_heartbeat(name: str, ts: Optional[str] = None) -> bool:
    return get_store().record_heartbeat(name, ts)
