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
    get_portfolio_history()   -> list[float] | None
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
    GetPortfolioHistoryRequest,
    LimitOrderRequest,
    MarketOrderRequest,
)

from config.settings import get_settings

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


def _map_account(account) -> dict:
    """Map an alpaca-py Account object to native-float account totals.
    Pure (takes any object with the expected attributes) → unit-testable."""
    return {
        "equity": _to_float_or_none(getattr(account, "equity", None)),
        "last_equity": _to_float_or_none(getattr(account, "last_equity", None)),
        "cash": _to_float_or_none(getattr(account, "cash", None)),
    }


def get_account_snapshot() -> dict:
    """Account equity / last_equity / cash as native floats (last_equity is the
    prior trading day's close, used for the daily return). Raises on failure —
    the Broker adapter / handler decides how to degrade."""
    return _map_account(_trading().get_account())


def get_positions() -> list:
    """Return list of open positions (alpaca-py Position objects)."""
    try:
        return _trading().get_all_positions()
    except Exception as e:
        log.error("[alpaca] get_positions failed: %s", e)
        return []


def _map_portfolio_history(history) -> list | None:
    """Map an alpaca-py PortfolioHistory to a list of native-float equity values
    (oldest→newest), dropping None / non-finite points. Returns None when there is
    no usable series — so the analytics layer falls back to the journal snapshots
    rather than fabricate a curve. Pure (takes any object with `.equity`) →
    unit-testable without network."""
    raw = getattr(history, "equity", None) or []
    vals = [v for v in (_to_float_or_none(x) for x in raw) if v is not None]
    return vals or None


def get_portfolio_history(period: str | None = None, timeframe: str | None = None) -> list | None:
    """Account equity curve from Alpaca's portfolio-history endpoint, as native
    floats oldest→newest. period/timeframe default to settings
    (alpaca_portfolio_period / _timeframe). Returns None on any failure or empty
    series — never raises, never fabricates."""
    try:
        s = get_settings()
        req = GetPortfolioHistoryRequest(
            period=period or s.alpaca_portfolio_period,
            timeframe=timeframe or s.alpaca_portfolio_timeframe,
        )
        history = _trading().get_portfolio_history(req)
        return _map_portfolio_history(history)
    except Exception as e:
        log.warning("[alpaca] get_portfolio_history failed: %s", e)
        return None


# ── Orders ────────────────────────────────────────────────────────────────────


# Order-dict time_in_force string -> alpaca-py enum. ABSENT/unknown -> DAY, so every existing
# order (no time_in_force field) is byte-equivalent to today's DAY orders. 'cls' = market-on-close.
_TIF_MAP = {
    "day": TimeInForce.DAY,
    "cls": TimeInForce.CLS,
    "opg": TimeInForce.OPG,
    "gtc": TimeInForce.GTC,
    "ioc": TimeInForce.IOC,
    "fok": TimeInForce.FOK,
}


def _order_tif(o: dict) -> "TimeInForce":
    return _TIF_MAP.get(str(o.get("time_in_force") or "day").lower(), TimeInForce.DAY)


def _build_order_request(o: dict, coid: str):
    """Build the alpaca-py request for one Order dict (testable without a client). time_in_force
    comes from the order (default DAY); only a 'limit' order_type with a limit_price is a limit."""
    side = OrderSide.BUY if o["side"] == "buy" else OrderSide.SELL
    tif = _order_tif(o)
    if o["order_type"] == "limit" and o.get("limit_price") is not None:
        return LimitOrderRequest(
            symbol=o["ticker"], qty=o["qty"], side=side, time_in_force=tif,
            limit_price=o["limit_price"], client_order_id=coid,
        )
    return MarketOrderRequest(
        symbol=o["ticker"], qty=o["qty"], side=side, time_in_force=tif, client_order_id=coid,
    )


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
            coid = f"{o['strategy_tag']}-{o['ticker']}-{uuid.uuid4().hex[:8]}"
            req = _build_order_request(o, coid)

            submitted = client.submit_order(req)
            reports.append(
                {
                    "ticker": o["ticker"],
                    "filled": True,  # accepted; actual fill confirmed by live monitor
                    "order_id": str(submitted.id),
                    "error": None,
                }
            )
            log.info(
                "[alpaca] Submitted %s %s x%d (id=%s)",
                o["side"],
                o["ticker"],
                o["qty"],
                submitted.id,
            )

        except Exception as e:
            reports.append(
                {
                    "ticker": o["ticker"],
                    "filled": False,
                    "order_id": None,
                    "error": str(e),
                }
            )
            log.error("[alpaca] Order failed for %s: %s", o["ticker"], e)

    return reports


def _map_asset_shortability(asset) -> dict:
    """Map an alpaca-py Asset to the broker-neutral shortability flags dict.
    Pure (takes any object with .shortable / .easy_to_borrow) -> unit-testable.
    A missing/unparseable flag becomes False (fail-safe: never guess 'shortable')."""
    return {
        "shortable": bool(getattr(asset, "shortable", False)),
        "easy_to_borrow": bool(getattr(asset, "easy_to_borrow", False)),
    }


def get_asset_shortability(symbols: list[str]) -> dict[str, dict]:
    """Per-asset shortability flags from Alpaca's Trading API (GET /v2/assets/{symbol},
    surfaced by alpaca-py's get_asset): {symbol: {"shortable": bool, "easy_to_borrow":
    bool}}. Iterates the given short-candidate names (equities change slowly; the caller
    caches on disk so a rebalance does not storm the API).

    A symbol that cannot be resolved (unknown/inactive) or whose lookup raises is
    OMITTED from the result -- the caller treats an absent symbol as NOT shortable
    (fail-safe). Never raises into the caller; never fabricates a 'yes'."""
    client = _trading()
    out: dict[str, dict] = {}
    for sym in symbols:
        try:
            asset = client.get_asset(sym)
        except Exception as e:  # unknown/inactive symbol must not sink the batch
            log.warning("[alpaca] get_asset(%s) failed: %s", sym, e)
            continue
        out[sym] = _map_asset_shortability(asset)
    log.info("[alpaca] shortability resolved for %d/%d symbol(s)", len(out), len(symbols))
    return out


def cancel_all_orders() -> int:
    """Cancel every open order. Returns count cancelled."""
    try:
        client = _trading()
        open_orders = client.get_orders(filter=GetOrdersRequest(status=QueryOrderStatus.OPEN))
        client.cancel_orders()
        log.warning("[alpaca] Cancelled %d open order(s)", len(open_orders))
        return len(open_orders)
    except Exception as e:
        log.error("[alpaca] cancel_all_orders failed: %s", e)
        return 0


def get_open_orders() -> list:
    """Return currently-open (resting) orders. Used by the live close path to
    avoid stacking a second flatten on one already working. Never raises — an
    empty list on failure keeps the guard fail-open (it treats 'unknown' as
    'nothing resting')."""
    try:
        return _trading().get_orders(filter=GetOrdersRequest(status=QueryOrderStatus.OPEN))
    except Exception as e:
        log.warning("[alpaca] get_open_orders failed: %s", e)
        return []


def cancel_orders_for(symbol: str) -> int:
    """Cancel only the OPEN orders for `symbol` — never other names' orders.

    Used to clear resting orders on a name BEFORE submitting its flatten, so a
    market close is never canceled by an account-wide cleanup (the account-wide
    cancel_all_orders() would cancel the just-submitted flatten, and — when several
    names close in one cycle — one name's cleanup would cancel another's flatten).
    Per-symbol cancellation touches no flatten (its own or others'). Returns the
    count cancelled; 0 on any error (logged, never raised)."""
    try:
        client = _trading()
        open_orders = client.get_orders(filter=GetOrdersRequest(status=QueryOrderStatus.OPEN))
    except Exception as e:
        log.error("[alpaca] cancel_orders_for(%s): could not list open orders: %s", symbol, e)
        return 0
    cancelled = 0
    for o in open_orders:
        if getattr(o, "symbol", None) != symbol:
            continue
        try:
            client.cancel_order_by_id(o.id)
            cancelled += 1
        except Exception as e:  # one bad cancel must not abort the rest
            log.warning("[alpaca] cancel_order_by_id failed for %s: %s", getattr(o, "id", "?"), e)
    if cancelled:
        log.info("[alpaca] cancelled %d resting order(s) for %s", cancelled, symbol)
    return cancelled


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


# ── Order status (fill reconciliation) ────────────────────────────────────────


def _to_float_or_none(value):
    """Native float, or None for None / unparseable / non-finite."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _iso_or_none(value):
    if value is None:
        return None
    iso = getattr(value, "isoformat", None)
    return iso() if callable(iso) else str(value)


def _map_order(order) -> dict:
    """Map an alpaca-py Order object to the broker-neutral status dict.
    Pure (takes any object with the expected attributes) → unit-testable."""
    raw_status = getattr(order, "status", "")
    # OrderStatus.FILLED / "filled" / enum.value → "filled"
    status = str(getattr(raw_status, "value", raw_status)).split(".")[-1].lower() or "unknown"
    return {
        "status": status,
        "filled_qty": _to_float_or_none(getattr(order, "filled_qty", 0)) or 0.0,
        "filled_avg_price": _to_float_or_none(getattr(order, "filled_avg_price", None)),
        "filled_at": _iso_or_none(getattr(order, "filled_at", None)),
        # Alpaca's Order model does not expose per-order fees; report None rather
        # than fabricate (equities are commission-free; use the activities API
        # for true fees if ever needed).
        "fees": _to_float_or_none(getattr(order, "commission", None)),
    }


def get_order_status(client_order_id: str) -> dict:
    """Look up an order by client_order_id and return its mapped status dict.
    On any lookup failure returns a structured 'unknown' (never fabricated)."""
    try:
        order = _trading().get_order_by_client_id(client_order_id)
    except Exception as e:
        log.warning("[alpaca] get_order_status(%s) failed: %s", client_order_id, e)
        return {
            "status": "unknown",
            "filled_qty": 0.0,
            "filled_avg_price": None,
            "filled_at": None,
            "fees": None,
        }
    return _map_order(order)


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
