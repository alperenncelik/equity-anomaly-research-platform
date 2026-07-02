"""control/alerts.py — one place to route operator alerts (errors / stalls).

Automated loops catch their top-level exceptions and call `notify_alert(text)` so the
operator learns something is wrong without watching logs. Transport-agnostic: it routes to
the configured control channel's `alert` (control/channel.py); swap `set_alert_sender` (or
the channel) for another transport/UI.

BEST-EFFORT: notify_alert never raises into the caller — a failing notifier must not mask
the original error it is reporting. Identical messages are de-duplicated within a short
window so a tight failing loop doesn't spam the operator.
"""

from __future__ import annotations

import logging
import time
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)

# De-dupe identical alert text within this window (seconds).
ALERT_DEDUPE_WINDOW_SEC = 300.0

_sender: Optional[Callable[[str], Awaitable[None]]] = None
_last_sent: dict[str, float] = {}


def set_alert_sender(fn: Optional[Callable[[str], Awaitable[None]]]) -> None:
    """Inject the async alert sender (DI / tests). None → fall back to Telegram."""
    global _sender
    _sender = fn


def reset_alert_dedupe() -> None:
    """Clear the de-dupe memory (tests)."""
    _last_sent.clear()


async def notify_alert(text: str, *, dedupe: bool = True) -> bool:
    """Send an operator alert (default channel: Telegram). Returns True if actually sent.
    Never raises — a notifier failure is logged, not propagated (it must not mask the
    caught error being reported). Identical text is skipped within the de-dupe window."""
    now = time.monotonic()
    if dedupe:
        last = _last_sent.get(text)
        if last is not None and (now - last) < ALERT_DEDUPE_WINDOW_SEC:
            return False
    try:
        sender = _sender
        if sender is None:
            from control.channel import get_control_channel

            sender = get_control_channel().alert
        await sender(text)
        _last_sent[text] = now
        return True
    except Exception as e:  # noqa: BLE001 — never mask the original error
        log.error("[alerts] notify_alert failed to deliver %r: %s", text[:80], e)
        return False
