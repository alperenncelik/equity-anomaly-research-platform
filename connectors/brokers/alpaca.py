"""
connectors/brokers/alpaca.py — Alpaca implementation of the Broker Protocol.

Thin adapter that delegates to the existing connectors.alpaca_connector
functions (the low-level alpaca-py integration), so behavior is identical to the
pre-abstraction code. Methods are called via the module so monkeypatching in
tests continues to work.
"""

from __future__ import annotations

from typing import Optional

from connectors import alpaca_connector as _ac


class AlpacaBroker:
    name = "alpaca"

    def submit_orders(self, orders: list[dict]) -> list[dict]:
        return _ac.submit_orders(orders)

    def get_account_equity(self) -> float:
        return _ac.get_account_equity()

    def get_account_snapshot(self) -> dict:
        return _ac.get_account_snapshot()

    def get_positions(self) -> list:
        return _ac.get_positions()

    def cancel_all_orders(self) -> int:
        return _ac.cancel_all_orders()

    def get_open_orders(self) -> list:
        # Resting orders (native alpaca-py Order objects, each exposing .symbol).
        # Consulted by risk.close_guard to avoid stacking duplicate flattens.
        return _ac.get_open_orders()

    def cancel_orders_for(self, symbol: str) -> int:
        # Cancel only THIS symbol's resting orders (per-symbol), so a flatten is
        # never canceled by an account-wide cleanup. Called BEFORE close_position.
        return _ac.cancel_orders_for(symbol)

    def get_asset_shortability(self, symbols: list[str]) -> dict[str, dict]:
        # {symbol: {"shortable": bool, "easy_to_borrow": bool}} for the given
        # short-candidate names. Absent symbols mean NOT shortable (fail-safe).
        # Used by the GP short leg to drop names the broker will not let us short.
        return _ac.get_asset_shortability(symbols)

    def close_position(self, symbol: str) -> None:
        return _ac.close_position(symbol)

    def liquidate_all(self) -> int:
        return _ac.liquidate_all_positions()

    def get_order_status(self, client_order_id: str) -> dict:
        return _ac.get_order_status(client_order_id)

    def get_portfolio_history(self) -> Optional[list]:
        # Equity curve from Alpaca's portfolio-history endpoint (native floats,
        # oldest→newest). Returns None on failure/empty so the analytics layer
        # falls back to the journal's daily snapshots rather than fabricate.
        return _ac.get_portfolio_history()
