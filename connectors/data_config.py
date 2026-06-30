"""
connectors/data_config.py

Configuration for the market-data layer (cache TTLs + rate limits).

Values are sourced from the unified, validated settings (config.settings), read
once when the shared MarketDataService is built. Defaults live in Settings and
are unchanged from the previous os.getenv fallbacks.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from config.settings import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DataLayerConfig:
    """Immutable snapshot of the data-layer tuning knobs."""

    # ── Cache TTLs (seconds) — how long a fetched value stays fresh ──────────
    ttl_closes: float
    ttl_news: float
    ttl_earnings: float
    ttl_fred: float
    ttl_fundamentals: float

    # ── Async rate limits — max upstream calls per provider per window ───────
    rate_window_sec: float
    rate_polygon: int
    rate_eodhd: int
    rate_fred: int

    @classmethod
    def from_env(cls) -> "DataLayerConfig":
        s = get_settings()
        return cls(
            ttl_closes=s.marketdata_ttl_closes_sec,
            ttl_news=s.marketdata_ttl_news_sec,
            ttl_earnings=s.marketdata_ttl_earnings_sec,
            ttl_fred=s.marketdata_ttl_fred_sec,
            ttl_fundamentals=s.marketdata_ttl_fundamentals_sec,
            rate_window_sec=s.marketdata_rate_window_sec,
            rate_polygon=s.marketdata_rate_polygon_per_window,
            rate_eodhd=s.marketdata_rate_eodhd_per_window,
            rate_fred=s.marketdata_rate_fred_per_window,
        )
