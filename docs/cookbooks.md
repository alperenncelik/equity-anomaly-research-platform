# Extensibility cookbooks

The unifying principle: **everything pluggable is an interface + a registry,
selected by config.** Each recipe is implement → register → enable. No fake data
— if a backend isn't ready, report unavailable.

---

## Add a data provider (price / news / earnings / macro)

The data layer is `MarketDataService` (`connectors/market_data.py`) composing
low-level clients behind structural `Protocol`s (`PriceProvider`,
`EarningsProvider`, `MacroProvider`).

1. **Implement a client** in `connectors/<name>_connector.py` with the methods
   the relevant Protocol declares (e.g. `get_closes(ticker, lookback_days)`),
   returning native floats and raising/`[]` on failure (never fabricating).
2. **Inject it** into the service: pass `MarketDataService(polygon=YourClient())`,
   or add a small selector if it should replace the default for everyone.
3. **Caching + rate limiting are free** — the service wraps every call in the
   shared TTL cache and per-provider async rate limiter. Add a TTL/rate field to
   `config/settings.py` + `.env.example` if it needs its own knob.
4. **Test** with an injected fake client (no network).

---

## Add a broker (e.g. Interactive Brokers)

Brokers live behind the `Broker` Protocol (`connectors/brokers/__init__.py`):
`submit_orders, get_account_equity, get_positions, cancel_all_orders,
close_position, liquidate_all, get_portfolio_history`. See the worked stub in
`connectors/brokers/ibkr.py`.

1. **Implement** `connectors/brokers/<name>.py` with a class conforming to
   `Broker`. Return the same fill-report shape as `AlpacaBroker`
   (`{ticker, filled, order_id, error}`). Do not fabricate fills.
2. **Register** it in `_make()` in `connectors/brokers/__init__.py`.
3. **Add config** if needed (host/port/clientId) to `config/settings.py` +
   `.env.example`.
4. **Enable** with `BROKER=<name>`. No other code changes — `execute_node`,
   the live monitor, and the scheduler depend only on the interface.
5. **Test** that the adapter conforms (`isinstance(b, Broker)`) and delegates;
   keep the offline pipeline green.

---

## Add a feature provider or agent

### Feature provider (fills an optional FeatureSet block)

Feature providers (`ai/providers/`) supply one optional block (`sentiment`,
`options`, `insider`) consumed by the agents. See the inert examples
(`ai/providers/sentiment.py`, etc.).

1. **Implement** a class with `name`, `slot` (one of the optional slots),
   `available()` (True only when a real backend + its env flag are present), and
   `features_for(ctx)` returning the block or `None`.
2. **Register** it (built-ins are wired in `_register_builtin`; or call
   `get_feature_registry().register(...)`).
3. **Enable** via its `FEATURE_*_ENABLED` flag once the backend exists. Until
   then `available()` stays False and the registry omits the block — never faked.
4. **Test** with a fake provider; assert the registry aggregates only available,
   non-None blocks.

### Agent

Agents (`agents/`) reason over the precomputed `FeatureSet` and must keep the
contract: figures are authoritative; the agent **selects/justifies** within hard
caps and never invents numbers. Keep deterministic fallbacks and downstream risk
validation. Wire a new agent into a node in `graph/nodes.py` only if the pipeline
needs it — do not change topology without cause.
