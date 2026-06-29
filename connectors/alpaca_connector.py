"""
connectors/alpaca_connector.py

Broker integration via alpaca-py (the current official SDK — the legacy
alpaca-trade-api is deprecated and pins an old websockets that conflicts
with LangGraph).

Works for both paper and live — controlled by the ALPACA_PAPER env var.

Exposes:
    get_account_equity()      -> float
    get_positions()           -> list[Position]
    submit_orders(orders)     -> list[dict]   (fill reports)
    cancel_all_orders()       -> int
    liquidate_all_positions() -> int
    close_position(symbol)    -> None
    get_last_price(ticker)    -> float | None
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import TYPE_CHECKING

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestTradeRequest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
)

if TYPE_CHECKING:
    from graph.state import Order

log = logging.getLogger(__name__)

_IS_PAPER = os.getenv("ALPACA_PAPER", "true").lower() != "false"


# ── Clients (lazy singletons) ─────────────────────────────────────────────────

_trading_client: TradingClient | None = None
_data_client: StockHistoricalDataClient | None = None


def _trading() -> TradingClient:
    global _trading_client
    if _trading_client is None:
        _trading_client = TradingClient(
            api_key=os.environ["ALPACA_API_KEY"],
            secret_key=os.environ["ALPACA_SECRET_KEY"],
            paper=_IS_PAPER,
        )
    return _trading_client


def _data() -> StockHistoricalDataClient:
    global _data_client
    if _data_client is None:
        _data_client = StockHistoricalDataClient(
            api_key=os.environ["ALPACA_API_KEY"],
            secret_key=os.environ["ALPACA_SECRET_KEY"],
        )
    return _data_client


# ── Account ───────────────────────────────────────────────────────────────────

def get_account_equity() -> float:
    """Return current account equity (cash + positions) in USD."""
    try:
        account = _trading().get_account()
        equity = float(account.equity)
        log.info("[alpaca] Account equity: $%s", f"{equity:,.2f}")
        return equity
    except Exception as e:
        log.error("[alpaca] get_account_equity failed: %s", e)
        raise


def get_positions() -> list:
    """Return list of open positions (alpaca-py Position objects)."""
    try:
        return _trading().get_all_positions()
    except Exception as e:
        log.error("[alpaca] get_positions failed: %s", e)
        return []


# ── Orders ────────────────────────────────────────────────────────────────────

def submit_orders(orders: list["Order"]) -> list[dict]:
    """
    Submit a list of Order dicts to Alpaca.

    Returns a parallel list of fill reports, one per order:
        {"ticker": str, "filled": bool, "order_id": str | None, "error": str | None}

    Orders are submitted independently — one failure does not block the rest.
    """
    client = _trading()
    reports: list[dict] = []

    for o in orders:
        try:
            side = OrderSide.BUY if o["side"] == "buy" else OrderSide.SELL
            coid = f"{o['strategy_tag']}-{o['ticker']}-{uuid.uuid4().hex[:8]}"

            if o["order_type"] == "limit" and o.get("limit_price") is not None:
                req = LimitOrderRequest(
                    symbol=o["ticker"], qty=o["qty"], side=side,
                    time_in_force=TimeInForce.DAY,
                    limit_price=o["limit_price"], client_order_id=coid,
                )
            else:
                req = MarketOrderRequest(
                    symbol=o["ticker"], qty=o["qty"], side=side,
                    time_in_force=TimeInForce.DAY, client_order_id=coid,
                )

            submitted = client.submit_order(req)
            reports.append({
                "ticker":   o["ticker"],
                "filled":   True,    # accepted; actual fill confirmed by live monitor
                "order_id": str(submitted.id),
                "error":    None,
            })
            log.info("[alpaca] Submitted %s %s x%d (id=%s)",
                     o["side"], o["ticker"], o["qty"], submitted.id)

        except Exception as e:
            reports.append({
                "ticker": o["ticker"], "filled": False,
                "order_id": None, "error": str(e),
            })
            log.error("[alpaca] Order failed for %s: %s", o["ticker"], e)

    return reports


def cancel_all_orders() -> int:
    """Cancel every open order. Returns count cancelled."""
    try:
        client = _trading()
        open_orders = client.get_orders(
            filter=GetOrdersRequest(status=QueryOrderStatus.OPEN)
        )
        client.cancel_orders()
        log.warning("[alpaca] Cancelled %d open order(s)", len(open_orders))
        return len(open_orders)
    except Exception as e:
        log.error("[alpaca] cancel_all_orders failed: %s", e)
        return 0


def liquidate_all_positions() -> int:
    """Close every open position at market. Returns count closed."""
    try:
        client = _trading()
        positions = client.get_all_positions()
        client.close_all_positions(cancel_orders=True)
        log.warning("[alpaca] Liquidated %d position(s)", len(positions))
        return len(positions)
    except Exception as e:
        log.error("[alpaca] liquidate_all_positions failed: %s", e)
        return 0


def close_position(symbol: str) -> None:
    """Close a single position at market."""
    _trading().close_position(symbol)


# ── Market data ───────────────────────────────────────────────────────────────

def get_last_price(ticker: str) -> float | None:
    """Latest trade price for a ticker. Returns None on failure."""
    try:
        req = StockLatestTradeRequest(symbol_or_symbols=ticker)
        trade = _data().get_stock_latest_trade(req)
        return float(trade[ticker].price)
    except Exception as e:
        log.warning("[alpaca] get_last_price failed for %s: %s", ticker, e)
        return None
