"""
connectors/brokers/ibkr.py — Interactive Brokers adapter (STUB).

This is a documented placeholder showing exactly how a second broker slots into
the system. It implements the Broker Protocol but every method raises — it does
NOT fabricate fills, equity, or positions. To make it real:

  1. Add a dependency (e.g. ib_insync) and a connection helper (host/port/
     clientId from settings; add IBKR_* fields to config/settings.py).
  2. Implement each method against the IB API:
       submit_orders        → ib.placeOrder(Contract, Order) per order, returning
                              the same {ticker, filled, order_id, error} report shape.
       get_account_equity   → ib.accountSummary() NetLiquidation.
       get_positions        → ib.positions() mapped to position objects.
       cancel_all_orders    → ib.reqGlobalCancel() / cancel per open order.
       close_position       → offsetting market order for the held quantity.
       liquidate_all        → close every position.
       get_portfolio_history→ ib.reqAccountUpdates / PnL history → list of equity.
  3. Set BROKER=ibkr. No other code changes — execute_node / live_monitor /
     scheduler already depend only on the Broker interface.
"""

from __future__ import annotations

from typing import Optional

_MSG = "IBKR broker adapter is a stub — implement against the IB API before enabling BROKER=ibkr."


class IBKRBroker:
    name = "ibkr"

    def submit_orders(self, orders: list[dict]) -> list[dict]:
        raise NotImplementedError(_MSG)

    def get_account_equity(self) -> float:
        raise NotImplementedError(_MSG)

    def get_account_snapshot(self) -> dict:
        raise NotImplementedError(_MSG)

    def get_positions(self) -> list:
        raise NotImplementedError(_MSG)

    def cancel_all_orders(self) -> int:
        raise NotImplementedError(_MSG)

    def close_position(self, symbol: str) -> None:
        raise NotImplementedError(_MSG)

    def liquidate_all(self) -> int:
        raise NotImplementedError(_MSG)

    def get_order_status(self, client_order_id: str) -> dict:
        raise NotImplementedError(_MSG)

    def get_asset_shortability(self, symbols: list[str]) -> dict[str, dict]:
        # IB exposes shortable-shares via reqMktData genericTick 236 / the SSD
        # (short-sale) fields; map to {symbol: {"shortable", "easy_to_borrow"}}.
        raise NotImplementedError(_MSG)

    def get_portfolio_history(self) -> Optional[list]:
        raise NotImplementedError(_MSG)
