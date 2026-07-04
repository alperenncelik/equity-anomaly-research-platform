# Brokers

Execution sits behind one `Broker` Protocol (`connectors/brokers/__init__.py`),
resolved at runtime from `BROKER` (default `alpaca`). `execute_node`, the live
risk monitor, and the scheduler depend only on the interface.

## Interface

```python
class Broker(Protocol):
    name: str
    def submit_orders(self, orders: list[dict]) -> list[dict]: ...
    def get_account_equity(self) -> float: ...
    def get_positions(self) -> list: ...
    def cancel_all_orders(self) -> int: ...
    def close_position(self, symbol: str) -> None: ...
    def liquidate_all(self) -> int: ...
    def get_portfolio_history(self) -> list | None: ...
```

`submit_orders` returns one report per order: `{ticker, filled, order_id, error}`.

## Adapters

- **AlpacaBroker** (`connectors/brokers/alpaca.py`) — default. Thin wrapper that
  delegates to the existing `connectors/alpaca_connector` (paper or live via
  `ALPACA_PAPER`). `get_portfolio_history()` pulls the account equity curve from
  Alpaca's portfolio-history endpoint (native floats, oldest→newest; window set by
  `ALPACA_PORTFOLIO_PERIOD`/`ALPACA_PORTFOLIO_TIMEFRAME`, default `1M`/`1D`). On
  any failure or empty series it returns `None`, so analytics falls back to the
  journal equity snapshots rather than fabricate a curve.
- **IBKRBroker** (`connectors/brokers/ibkr.py`) — documented **stub**. Conforms
  to the Protocol but every method raises; it never fabricates fills. The file
  documents exactly how to implement each method against the IB API.

## Selecting / adding

`get_broker()` builds the configured adapter once. Set `BROKER=alpaca|ibkr`. To
add a broker, implement the Protocol, register it in `_make()`, add any config,
and set `BROKER=<name>` — see [cookbooks](cookbooks.md#add-a-broker).
