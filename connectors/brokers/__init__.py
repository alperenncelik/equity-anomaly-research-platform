"""
connectors/brokers/ — broker abstraction.

A single Broker Protocol that execute_node, the live monitor, and the scheduler
depend on, resolved at runtime from settings.broker (env BROKER, default
"alpaca"). The existing Alpaca code is wrapped by AlpacaBroker; an `ibkr` adapter
is a documented stub (interface only — it raises, it never fabricates fills).

Add a future broker = implement Broker, add it to _make(), set BROKER=<name>.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional, Protocol, runtime_checkable

from config.settings import get_settings

log = logging.getLogger(__name__)


@runtime_checkable
class Broker(Protocol):
    name: str

    def submit_orders(self, orders: list[dict]) -> list[dict]: ...
    def get_account_equity(self) -> float: ...
    def get_positions(self) -> list: ...
    def cancel_all_orders(self) -> int: ...
    def close_position(self, symbol: str) -> None: ...
    def liquidate_all(self) -> int: ...
    def get_portfolio_history(self) -> Optional[list]: ...


def _make(name: str) -> Broker:
    name = (name or "alpaca").lower()
    if name == "alpaca":
        from connectors.brokers.alpaca import AlpacaBroker
        return AlpacaBroker()
    if name == "ibkr":
        from connectors.brokers.ibkr import IBKRBroker
        return IBKRBroker()
    raise ValueError(f"unknown BROKER={name!r} (supported: alpaca, ibkr)")


# ── documented singleton ────────────────────────────────────────────────────────
_broker: Broker | None = None
_lock = threading.Lock()


def get_broker() -> Broker:
    """Return the configured broker adapter (built on first use)."""
    global _broker
    if _broker is None:
        with _lock:
            if _broker is None:
                _broker = _make(get_settings().broker)
                log.info("[broker] using %s adapter", _broker.name)
    return _broker


def reset_broker() -> None:
    """Drop the cached broker (test/ops helper after changing BROKER)."""
    global _broker
    _broker = None
