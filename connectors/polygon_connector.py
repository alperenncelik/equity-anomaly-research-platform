"""
connectors/polygon_connector.py

Polygon.io REST client for price history + news.

This module exposes a `PolygonClient` class (the dependency-injectable unit
used by MarketDataService) plus thin module-level functions kept for backward
compatibility. Strategies should NOT import this module directly — they go
through connectors.market_data.MarketDataService.

Polygon Starter plan: $29–79/mo. Free tier works for testing (5 req/min).
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://api.polygon.io"


class PolygonClient:
    """Low-level Polygon REST client. Construct with an explicit api_key/session
    for testing, or leave defaults to read POLYGON_API_KEY from the environment."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 15,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("POLYGON_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout

    def get_closes(self, ticker: str, lookback_days: int = 60) -> list[float]:
        """
        Return adjusted close prices for the last `lookback_days` trading days.

        Raises RuntimeError if the API key is missing or the request fails.
        """
        if not self.api_key:
            raise RuntimeError("POLYGON_API_KEY not set")

        end = date.today()
        start = end - timedelta(days=int(lookback_days * 1.6) + 5)  # buffer for weekends/holidays

        url = (
            f"{self.base_url}/v2/aggs/ticker/{ticker}/range/1/day/"
            f"{start.isoformat()}/{end.isoformat()}"
            f"?adjusted=true&sort=asc&limit=5000&apiKey={self.api_key}"
        )

        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
        except requests.exceptions.HTTPError as e:
            # Surface the HTTP status (e.g. 401/403 bad key, 429 rate limit) with context
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[polygon] get_closes(%s) HTTP %s: %s", ticker, status, body)
            raise RuntimeError(f"Polygon get_closes failed for {ticker} (HTTP {status})") from e
        except requests.exceptions.RequestException as e:
            log.error("[polygon] get_closes(%s) request error: %s", ticker, e)
            raise RuntimeError(f"Polygon get_closes failed for {ticker}: {e}") from e

        results = resp.json().get("results", [])

        closes = [bar["c"] for bar in results if "c" in bar]
        if not closes:
            log.warning("[polygon] %s returned no closes (check ticker/plan/date range)", ticker)
        elif len(closes) < lookback_days:
            log.warning(
                "[polygon] %s returned %d closes (<%d requested)",
                ticker,
                len(closes),
                lookback_days,
            )

        return closes[-lookback_days:]

    def get_news(self, ticker: str, limit: int = 10) -> list[dict]:
        """
        Return recent news articles for a ticker.
        Each item: {title, published_utc, article_url, description}.
        """
        if not self.api_key:
            raise RuntimeError("POLYGON_API_KEY not set")

        url = (
            f"{self.base_url}/v2/reference/news"
            f"?ticker={ticker}&limit={limit}&order=desc&apiKey={self.api_key}"
        )
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
        except requests.exceptions.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", "?")
            log.error("[polygon] get_news(%s) failed (HTTP %s): %s", ticker, status, e)
            raise RuntimeError(f"Polygon get_news failed for {ticker}: {e}") from e
        return resp.json().get("results", [])


# ── Backward-compatible module-level functions ───────────────────────────────
# Kept so any legacy caller keeps working. New code uses PolygonClient via
# MarketDataService.

_default_client: PolygonClient | None = None


def _get_default_client() -> PolygonClient:
    global _default_client
    if _default_client is None:
        _default_client = PolygonClient()
    return _default_client


def get_closes(ticker: str, lookback_days: int = 60) -> list[float]:
    return _get_default_client().get_closes(ticker, lookback_days)


def get_news(ticker: str, limit: int = 10) -> list[dict]:
    return _get_default_client().get_news(ticker, limit)
