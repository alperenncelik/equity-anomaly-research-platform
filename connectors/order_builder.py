"""
connectors/order_builder.py

Converts PortfolioSignal dicts into broker-ready Order dicts.

Sizing:
  size_usd from the portfolio agent is converted to whole-share quantity
  using the latest market price. Fractional shares are floored.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

from connectors.alpaca_connector import get_last_price

if TYPE_CHECKING:
    from graph.state import Order, PortfolioSignal

log = logging.getLogger(__name__)


def signals_to_orders(signals: list["PortfolioSignal"]) -> list["Order"]:
    """
    Convert each PortfolioSignal to an Order.

    - long  → buy
    - short → sell  (Alpaca handles short-selling on marginable accounts)
    - qty   = floor(size_usd / last_price)
    - skips any signal where price lookup fails or qty rounds to 0
    """
    orders: list["Order"] = []

    for sig in signals:
        price = get_last_price(sig["ticker"])
        if price is None or price <= 0:
            log.warning("[order_builder] No price for %s — skipping", sig["ticker"])
            continue

        qty = math.floor(sig["size_usd"] / price)
        if qty < 1:
            log.warning("[order_builder] %s qty rounds to 0 (size=$%.0f, px=$%.2f) — skipping",
                        sig["ticker"], sig["size_usd"], price)
            continue

        # Tag pair legs with their pair_id so both legs attribute to one position.
        pair_id = sig.get("pair_id")
        strategy_tag = f"{sig['strategy']}:{pair_id}" if pair_id else sig["strategy"]

        orders.append({
            "ticker":       sig["ticker"],
            "side":         "buy" if sig["side"] == "long" else "sell",
            "qty":          qty,
            "order_type":   "market",
            "limit_price":  None,
            "strategy_tag": strategy_tag,
        })
        log.info("[order_builder] %s %s x%d @ ~$%.2f [%s]",
                 sig["side"], sig["ticker"], qty, price, sig["strategy"])

    return orders
