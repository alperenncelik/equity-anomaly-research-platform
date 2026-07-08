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


def _current_signed_qty(broker) -> dict[str, float] | None:
    """{symbol: signed share qty} from broker positions (short = negative), or None
    if positions can't be fetched (caller fails safe -> no orders)."""
    try:
        positions = broker.get_positions()
    except Exception as e:
        log.warning("[rebalance] positions unavailable (%s) — no orders", e)
        return None
    out: dict[str, float] = {}
    for p in positions:
        sym = getattr(p, "symbol", None)
        if not sym:
            continue
        try:
            out[sym] = float(getattr(p, "qty", 0) or 0)
        except (TypeError, ValueError):
            out[sym] = 0.0
    return out


def rebalance_orders(target_signals: list["PortfolioSignal"], broker) -> list["Order"]:
    """Diff a TARGET basket against current broker positions → Order list.

    Used by the monthly GP rebalance. ASSUMES the current book IS this strategy's
    book — valid when the strategy is the sole active one (live_strategies == ["gp"]):
      * a target name is opened/adjusted to its target SIGNED share count
        (buy/sell the delta vs the current holding);
      * a HELD name absent from the target basket is CLOSED (flattened);
      * a target name whose live price is missing / <= 0 / below the data-sanity
        floor is left AS-IS — never sized off bad data, and never mistaken for a
        drop-and-close.
    Whole-share (floored). Fails safe: returns [] if positions can't be fetched.
    Closes need no price (qty is the known holding); only opens/adjusts price-size.
    """
    current = _current_signed_qty(broker)
    if current is None:
        return []

    min_price = get_settings().order_min_price_usd
    target_tickers = {s["ticker"] for s in target_signals}
    target_qty: dict[str, int] = {}
    for sig in target_signals:
        tk = sig["ticker"]
        price = get_last_price(tk)
        if price is None or price <= 0 or price < min_price:
            log.warning(
                "[rebalance] %s price %s unusable (< $%.2f floor / missing) — leaving as-is",
                tk,
                f"{price:.4f}" if isinstance(price, (int, float)) else price,
                min_price,
            )
            continue
        shares = math.floor(abs(sig["size_usd"]) / price)
        if shares < 1:
            log.info("[rebalance] %s target rounds to 0 shares — skipping", tk)
            continue
        target_qty[tk] = shares if sig["side"] == "long" else -shares

    orders: list["Order"] = []
    for tk in sorted(set(current) | set(target_qty)):
        cur = current.get(tk, 0.0)
        if tk in target_qty:
            delta = target_qty[tk] - cur
        elif tk in target_tickers:
            continue  # a target name skipped for bad price → leave the holding as-is
        else:
            delta = -cur  # held but not in the target basket → close it
        d = int(round(delta))
        if d == 0:
            continue
        orders.append(
            {
                "ticker": tk,
                "side": "buy" if d > 0 else "sell",
                "qty": abs(d),
                "order_type": "market",
                "limit_price": None,
                "strategy_tag": "gp",
            }
        )
    log.info("[rebalance] %d order(s) to reach the target basket", len(orders))
    return orders
