"""
connectors/data_config.py

Env-driven configuration for the market-data layer (cache TTLs + rate limits).

Every value is read from the environment (.env via python-dotenv) with a safe
default, so the cache and rate limiter are tunable without code changes. Read
once when the shared MarketDataService is built (after dotenv has loaded).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

log = logging.getLogger(__name__)


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("[data_config] %s=%r is not a number — using default %s", name, raw, default)
        return default


def _int(name: str, default: int) -> int:
    return int(_float(name, float(default)))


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
        return cls(
            ttl_closes=_float("MARKETDATA_TTL_CLOSES_SEC", 300.0),
            ttl_news=_float("MARKETDATA_TTL_NEWS_SEC", 300.0),
            ttl_earnings=_float("MARKETDATA_TTL_EARNINGS_SEC", 3600.0),
            ttl_fred=_float("MARKETDATA_TTL_FRED_SEC", 3600.0),
            ttl_fundamentals=_float("MARKETDATA_TTL_FUNDAMENTALS_SEC", 86400.0),
            rate_window_sec=_float("MARKETDATA_RATE_WINDOW_SEC", 60.0),
            rate_polygon=_int("MARKETDATA_RATE_POLYGON_PER_WINDOW", 5),
            rate_eodhd=_int("MARKETDATA_RATE_EODHD_PER_WINDOW", 20),
            rate_fred=_int("MARKETDATA_RATE_FRED_PER_WINDOW", 120),
        )
