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

from config.settings import get_settings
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
    - skips any signal where price lookup fails, price is implausibly low, or
      qty rounds to 0
    """
    orders: list["Order"] = []
    min_price = get_settings().order_min_price_usd

    for sig in signals:
        price = get_last_price(sig["ticker"])
        if price is None or price <= 0:
            log.warning("[order_builder] No price for %s — skipping", sig["ticker"])
            continue
        # Data sanity: a stale/corrupt sub-$min print (halted/delisted name showing
        # an apparent ~-100% collapse) must not be sized into a phantom order.
        if price < min_price:
            log.warning(
                "[order_builder] %s last price $%.4f < $%.2f floor — skipping (bad/stale data)",
                sig["ticker"],
                price,
                min_price,
            )
            continue

        qty = math.floor(sig["size_usd"] / price)
        if qty < 1:
            log.warning(
                "[order_builder] %s qty rounds to 0 (size=$%.0f, px=$%.2f) — skipping",
                sig["ticker"],
                sig["size_usd"],
                price,
            )
            continue

        # Tag pair legs with their pair_id so both legs attribute to one position.
        pair_id = sig.get("pair_id")
        strategy_tag = f"{sig['strategy']}:{pair_id}" if pair_id else sig["strategy"]

        orders.append(
            {
                "ticker": sig["ticker"],
                "side": "buy" if sig["side"] == "long" else "sell",
                "qty": qty,
                "order_type": "market",
                "limit_price": None,
                "strategy_tag": strategy_tag,
            }
        )
        log.info(
            "[order_builder] %s %s x%d @ ~$%.2f [%s]",
            sig["side"],
            sig["ticker"],
            qty,
            price,
            sig["strategy"],
        )

    return orders


def drop_held_orders(orders: list["Order"], broker) -> list["Order"]:
    """
    Anti-stacking guard: drop orders for names/pairs already open at the broker so
    the daily run cannot pile a second lot on top of an existing position.

    A ticker already held → its order is skipped. For pair legs, if EITHER leg of
    the pair is held, BOTH legs are skipped (so we never half-open a pair on top
    of an existing one). Fails OPEN — if positions can't be fetched, all orders
    are submitted (and it's logged) rather than silently dropping trades.
    """
    try:
        held = {getattr(p, "symbol", None) for p in broker.get_positions()}
    except Exception as e:
        log.warning(
            "[order_builder] anti-stacking: could not fetch positions (%s) — submitting all", e
        )
        return list(orders)

    held.discard(None)
    if not held:
        return list(orders)

    # Pairs whose pair_id has at least one leg currently held.
    held_pairs: set[str] = set()
    for o in orders:
        pair_id = _pair_id_of(o.get("strategy_tag"))
        if pair_id and any(leg in held for leg in pair_id.split("-", 1)):
            held_pairs.add(pair_id)

    kept: list["Order"] = []
    for o in orders:
        pair_id = _pair_id_of(o.get("strategy_tag"))
        if o["ticker"] in held:
            log.info("[order_builder] anti-stacking: skip %s — already held", o["ticker"])
            continue
        if pair_id and pair_id in held_pairs:
            log.info(
                "[order_builder] anti-stacking: skip %s — pair %s already open",
                o["ticker"],
                pair_id,
            )
            continue
        kept.append(o)
    return kept


def _pair_id_of(strategy_tag) -> str | None:
    if strategy_tag and ":" in str(strategy_tag):
        return str(strategy_tag).split(":", 1)[1]
    return None
