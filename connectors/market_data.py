"""
connectors/market_data.py

Centralized market-data access layer.

MarketDataService is the single entry point for all external market data.
It composes three low-level provider clients:

    PolygonClient  — price history + news
    EODHDClient    — earnings calendar
    FREDClient     — macro series (VIX, yield curve, PMI proxy)

Strategies depend on this service, never on the provider clients or `requests`
directly. The providers are injected into the service (constructor DI), and the
service is injected into the strategies (parameter DI with a shared-singleton
default), so the whole data layer is swappable/mockable for testing without
touching trading logic.

Caching / de-duplication
-------------------------
Every fetch goes through a process-wide SharedCache (connectors/cache.py):

  * Results are cached with a per-category TTL (configurable via .env, see
    connectors/data_config.py).
  * Concurrent requests for the SAME key are coalesced — if several modules ask
    for the same ticker/date range at once, exactly ONE upstream API call runs
    and the rest receive that result.

Both a synchronous API (used by the strategies today) and an asynchronous API
(`aget_*`, for any future async consumer) are provided. They share the same
cache, so a value fetched on one path is a hit on the other. The async path
additionally throttles upstream calls through a non-blocking AsyncRateLimiter
(per provider, configurable via .env).

Usage:
    from connectors.market_data import get_market_data_service
    md = get_market_data_service()
    closes = md.get_closes("AAPL")            # sync
    closes = await md.aget_closes("AAPL")     # async (rate-limited, non-blocking)

Testing (inject fakes + an isolated cache):
    svc = MarketDataService(polygon=FakePolygon(), eodhd=FakeEODHD(),
                            fred=FakeFRED(), cache=SharedCache())
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from connectors.cache import SharedCache, get_shared_cache
from connectors.data_config import DataLayerConfig
from connectors.eodhd_connector import EODHDClient, EODHDPriceProvider
from connectors.fred_connector import FREDClient
from connectors.polygon_connector import PolygonClient
from connectors.rate_limiter import AsyncRateLimiter

log = logging.getLogger(__name__)


# ── Provider protocols (structural typing — any object with these methods works,
#    which is what makes the service trivially mockable in tests) ─────────────


class PriceProvider(Protocol):
    def get_closes(self, ticker: str, lookback_days: int = 60) -> list[float]: ...
    def get_news(self, ticker: str, limit: int = 10) -> list[dict]: ...

    # Point-in-time variant for the OFFLINE backtest engine (additive; live code
    # uses get_closes). end_date is a date or 'YYYY-MM-DD' string.
    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]: ...


class EarningsProvider(Protocol):
    def get_earnings_calendar(self, lookback_days: int) -> list[dict]: ...
    def get_fundamentals(self, ticker: str) -> dict: ...


class MacroProvider(Protocol):
    def get_series_latest(self, series_id: str, fallback: float = 0.0) -> float: ...


class MarketDataService:
    """Facade over the Polygon / EODHD / FRED providers.

    Providers default to env-configured real clients but can be injected for
    testing or to point at alternative sources. Fetches are cached + coalesced
    through a shared cache; the async API is additionally rate-limited.
    """

    def __init__(
        self,
        polygon: PriceProvider | None = None,
        eodhd: EarningsProvider | None = None,
        fred: MacroProvider | None = None,
        cache: SharedCache | None = None,
        config: DataLayerConfig | None = None,
        price_asof: PriceProvider | None = None,
        price_asof_source: str | None = None,
        price_asof_adjustment: str | None = None,
    ) -> None:
        self.polygon: PriceProvider = polygon or PolygonClient()
        self.eodhd: EarningsProvider = eodhd or EODHDClient()
        self.fred: MacroProvider = fred or FREDClient()

        self._cache: SharedCache = cache or get_shared_cache()
        self._cfg: DataLayerConfig = config or DataLayerConfig.from_env()

        # -- OFFLINE backtest price source (ADDITIVE; default stays Polygon) --
        # get_closes_asof / get_bars_asof route through `_price_asof`; the live
        # get_closes()/news path stays Polygon regardless. Selected by the
        # BACKTEST_PRICE_SOURCE / BACKTEST_PRICE_ADJUSTMENT typed settings, or by
        # constructor injection (tests / scripts). Caches are namespaced by
        # `price_asof_tag` (source AND, for EODHD, the adjustment mode) so
        # switching source or mode can never serve stale cross-config values.
        if price_asof is not None:
            self.price_asof_source = (price_asof_source or "injected").lower()
            self._price_asof: PriceProvider = price_asof
            # Prefer the provider's own tag (e.g. EODHD split_only vs
            # total_return); fall back to the source name for plain fakes.
            self.price_asof_tag = str(
                getattr(price_asof, "price_asof_tag", None) or self.price_asof_source
            ).lower()
        else:
            src = price_asof_source
            adj = price_asof_adjustment
            if src is None or adj is None:
                from config.settings import get_settings  # documented singleton

                settings = get_settings()
                src = src if src is not None else settings.backtest_price_source
                adj = adj if adj is not None else settings.backtest_price_adjustment
            src = (src or "polygon").lower()
            if src == "eodhd":
                self._price_asof = EODHDPriceProvider(adjustment=adj)
                # tag reflects the resolved (validated) mode on the provider
                self.price_asof_tag = self._price_asof.price_asof_tag
            else:
                if src != "polygon":
                    log.warning(
                        "[market_data] unknown backtest_price_source %r -- using polygon", src
                    )
                    src = "polygon"
                self._price_asof = self.polygon
                self.price_asof_tag = "polygon"  # unchanged historical namespace
            self.price_asof_source = src

        # One non-blocking async rate limiter per upstream provider.
        w = self._cfg.rate_window_sec
        self._limiters = {
            "polygon": AsyncRateLimiter(self._cfg.rate_polygon, w),
            "eodhd": AsyncRateLimiter(self._cfg.rate_eodhd, w),
            "fred": AsyncRateLimiter(self._cfg.rate_fred, w),
        }
        log.info(
            "[market_data] cache TTLs (s): closes=%.0f news=%.0f earnings=%.0f fred=%.0f | "
            "rate/%.0fs: polygon=%d eodhd=%d fred=%d",
            self._cfg.ttl_closes,
            self._cfg.ttl_news,
            self._cfg.ttl_earnings,
            self._cfg.ttl_fred,
            w,
            self._cfg.rate_polygon,
            self._cfg.rate_eodhd,
            self._cfg.rate_fred,
        )

    # ── Prices / news (Polygon) ──────────────────────────────────────────────
    def get_closes(self, ticker: str, lookback_days: int = 60) -> list[float]:
        return self._cache.get_or_compute(
            ("polygon:closes", ticker, lookback_days),
            self._cfg.ttl_closes,
            lambda: self.polygon.get_closes(ticker, lookback_days),
        )

    def get_news(self, ticker: str, limit: int = 10) -> list[dict]:
        return self._cache.get_or_compute(
            ("polygon:news", ticker, limit),
            self._cfg.ttl_news,
            lambda: self.polygon.get_news(ticker, limit),
        )

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        """POINT-IN-TIME closes for the OFFLINE backtest (last `lookback_days`
        closes on/before end_date). The cache key includes the as-of date so each
        simulated day is a distinct entry and backtest days never collide with each
        other or with the live get_closes() cache. Additive — live code unchanged.
        Routed through the selected backtest price source (default polygon; the
        key is namespaced by `price_asof_tag`, so 'polygon:closes_asof' keys are
        byte-for-byte what they were before this option existed, while EODHD
        split_only and total_return get distinct keys)."""
        return self._cache.get_or_compute(
            (f"{self.price_asof_tag}:closes_asof", ticker, str(end_date), lookback_days),
            self._cfg.ttl_closes,
            lambda: self._price_asof.get_closes_asof(ticker, end_date, lookback_days),
        )

    def get_bars_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[dict]:
        """POINT-IN-TIME raw daily bars (incl. VOLUME) for the OFFLINE backtest,
        when the selected price source supports them (EODHD does; Polygon's
        connector currently discards volume). Unsupported source -> [] with a
        warning -- reported unavailable, never fabricated."""
        fetch = getattr(self._price_asof, "get_bars_asof", None)
        if fetch is None:
            log.warning(
                "[market_data] get_bars_asof unsupported by price source %r -- "
                "returning [] (unavailable, not fabricated)",
                self.price_asof_source,
            )
            return []
        return self._cache.get_or_compute(
            (f"{self.price_asof_tag}:bars_asof", ticker, str(end_date), lookback_days),
            self._cfg.ttl_closes,
            lambda: fetch(ticker, end_date, lookback_days),
        )

    # ── Earnings + fundamentals (EODHD) ──────────────────────────────────────
    def get_recent_earnings(self, lookback_days: int) -> list[dict]:
        return self._cache.get_or_compute(
            ("eodhd:earnings", lookback_days),
            self._cfg.ttl_earnings,
            lambda: self.eodhd.get_earnings_calendar(lookback_days),
        )

    def get_fundamentals(self, ticker: str) -> dict:
        return self._cache.get_or_compute(
            ("eodhd:fundamentals", ticker),
            self._cfg.ttl_fundamentals,
            lambda: self.eodhd.get_fundamentals(ticker),
        )

    # ── Macro (FRED) ─────────────────────────────────────────────────────────
    def get_fred_latest(self, series_id: str, fallback: float = 0.0) -> float:
        return self._cache.get_or_compute(
            ("fred:series", series_id),
            self._cfg.ttl_fred,
            lambda: self.fred.get_series_latest(series_id, fallback),
        )

    # ── Async API ─────────────────────────────────────────────────────────────
    # Same cache + coalescing as above, plus a non-blocking per-provider rate
    # limiter. The existing sync client runs in a worker thread so the event
    # loop is never blocked. Cache hits skip both the thread hop and the limiter.

    async def aget_closes(self, ticker: str, lookback_days: int = 60) -> list[float]:
        async def fetch() -> list[float]:
            async with self._limiters["polygon"]:
                return await asyncio.to_thread(self.polygon.get_closes, ticker, lookback_days)

        return await self._cache.aget_or_compute(
            ("polygon:closes", ticker, lookback_days), self._cfg.ttl_closes, fetch
        )

    async def aget_news(self, ticker: str, limit: int = 10) -> list[dict]:
        async def fetch() -> list[dict]:
            async with self._limiters["polygon"]:
                return await asyncio.to_thread(self.polygon.get_news, ticker, limit)

        return await self._cache.aget_or_compute(
            ("polygon:news", ticker, limit), self._cfg.ttl_news, fetch
        )

    async def aget_recent_earnings(self, lookback_days: int) -> list[dict]:
        async def fetch() -> list[dict]:
            async with self._limiters["eodhd"]:
                return await asyncio.to_thread(self.eodhd.get_earnings_calendar, lookback_days)

        return await self._cache.aget_or_compute(
            ("eodhd:earnings", lookback_days), self._cfg.ttl_earnings, fetch
        )

    async def aget_fundamentals(self, ticker: str) -> dict:
        async def fetch() -> dict:
            async with self._limiters["eodhd"]:
                return await asyncio.to_thread(self.eodhd.get_fundamentals, ticker)

        return await self._cache.aget_or_compute(
            ("eodhd:fundamentals", ticker), self._cfg.ttl_fundamentals, fetch
        )

    async def aget_fred_latest(self, series_id: str, fallback: float = 0.0) -> float:
        async def fetch() -> float:
            async with self._limiters["fred"]:
                return await asyncio.to_thread(self.fred.get_series_latest, series_id, fallback)

        return await self._cache.aget_or_compute(
            ("fred:series", series_id), self._cfg.ttl_fred, fetch
        )


# ── Shared singleton ─────────────────────────────────────────────────────────
# One service (sharing one cache and its de-duplicated fetches) reused across
# the process. Strategy functions fall back to this when no service is injected.

_default_service: MarketDataService | None = None


def get_market_data_service() -> MarketDataService:
    """Return the shared MarketDataService, building it on first use."""
    global _default_service
    if _default_service is None:
        _default_service = MarketDataService()
        log.info("[market_data] Initialized shared MarketDataService (Polygon/EODHD/FRED)")
    return _default_service
