# Data layer

`MarketDataService` (`connectors/market_data.py`) is the single entry point for
external market data. It composes provider clients behind structural Protocols:

- `PolygonClient` — `get_closes`, `get_news`
- `EODHDClient` — `get_earnings_calendar`, `get_fundamentals` (incl. GICS sector)
- `FREDClient` — `get_series_latest`

## Caching + coalescing

Every fetch goes through a process-wide `SharedCache` (`connectors/cache.py`):

- **TTL per category** (configurable, see `docs/platform/ENVIRONMENT.md`).
- **Single-flight coalescing** — concurrent requests for the same key trigger one
  upstream call; the rest receive that result. Thread-safe (sync path) and
  async-safe (async path), sharing one store.

## Rate limiting

`AsyncRateLimiter` (`connectors/rate_limiter.py`) caps upstream calls per
provider per window. Non-blocking and FIFO-fair: a waiter parks on a future
resolved by `loop.call_later` — no `sleep()`, the event loop stays responsive.

## Sync + async APIs

`get_closes` / `aget_closes`, etc. The async variants run the sync client in a
worker thread, gated by the rate limiter, and share the cache with the sync path.

## Usage

```python
from connectors.market_data import get_market_data_service
md = get_market_data_service()
closes = md.get_closes("AAPL", lookback_days=60)   # cached, coalesced
```

Inject fakes for tests: `MarketDataService(polygon=FakePolygon(), cache=SharedCache())`.

To add a provider, see [cookbooks](cookbooks.md#add-a-data-provider).
