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
import time
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://api.polygon.io"

# Network resilience defaults. A single transient Polygon hiccup (timeout, reset,
# truncated chunked body) must NOT crash a long backtest or a live scheduler run,
# so we retry those EXCEPTIONS with exponential backoff. HTTP status errors
# (401/403/429/5xx surfaced by raise_for_status) are NOT retried — they don't fix
# themselves on retry — and a genuine EMPTY result is still returned as empty
# (only exceptions are retried; the no-fabrication contract is unchanged).
DEFAULT_TIMEOUT_SEC = 30  # was 15 — Polygon aggs for wide ranges can be slow
DEFAULT_MAX_RETRIES = 4  # 4 retries after the first try (5 attempts total)
DEFAULT_BACKOFF_SEC = 1.0  # base; delay before retry N (0-indexed) = base * 2**N → 1s,2s,4s,8s

# Transient network exceptions worth retrying. `Timeout` covers ReadTimeout +
# ConnectTimeout; ConnectionError covers resets/DNS blips; ChunkedEncodingError is a
# truncated streamed body. All are subclasses of RequestException but caught FIRST.
_TRANSIENT_EXCEPTIONS = (
    requests.exceptions.Timeout,
    requests.exceptions.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
)


def _as_date(value) -> date:
    """Coerce a date or 'YYYY-MM-DD' string to a date (raises on anything else)."""
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


class PolygonClient:
    """Low-level Polygon REST client. Construct with an explicit api_key/session
    for testing, or leave defaults to read POLYGON_API_KEY from the environment."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = DEFAULT_TIMEOUT_SEC,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_sec: float = DEFAULT_BACKOFF_SEC,
        sleep=time.sleep,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("POLYGON_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec
        # Injectable so tests can retry without real sleeps (DI, not a global patch).
        self._sleep = sleep

    def _request_json(self, url: str, ctx: str) -> dict:
        """GET `url` and return parsed JSON, RETRYING transient network exceptions
        (timeouts / connection resets / truncated bodies) with exponential backoff
        (1s, 2s, 4s, 8s) before giving up. HTTP status errors are NOT retried. Raises
        RuntimeError on permanent failure. `ctx` is a short label for logs/errors,
        e.g. 'get_closes(AAPL)'. Never fabricates — callers still see real JSON."""
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._session.get(url, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()
            except requests.exceptions.HTTPError as e:
                status = getattr(e.response, "status_code", "?")
                body = e.response.text[:200] if e.response is not None else ""
                log.error("[polygon] %s HTTP %s: %s", ctx, status, body)
                raise RuntimeError(f"Polygon {ctx} failed (HTTP {status})") from e
            except _TRANSIENT_EXCEPTIONS as e:
                last = e
                if attempt < self.max_retries:
                    delay = self.backoff_sec * (2**attempt)
                    log.warning(
                        "[polygon] %s transient error (attempt %d/%d): %s — retrying in %.0fs",
                        ctx,
                        attempt + 1,
                        self.max_retries + 1,
                        e,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                log.error("[polygon] %s failed after %d attempts: %s", ctx, self.max_retries + 1, e)
                raise RuntimeError(f"Polygon {ctx} failed after retries: {e}") from e
            except requests.exceptions.RequestException as e:
                # Non-transient request error (bad URL, TooManyRedirects, …) — no retry.
                log.error("[polygon] %s request error: %s", ctx, e)
                raise RuntimeError(f"Polygon {ctx} failed: {e}") from e
        # Loop always returns or raises; this satisfies type-checkers only.
        raise RuntimeError(f"Polygon {ctx} failed: {last}")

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

        results = self._request_json(url, f"get_closes({ticker})").get("results", [])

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

    def _aggs_closes(self, ticker: str, start: date, end: date, lookback_days: int) -> list[float]:
        """Fetch adjusted daily closes for [start, end] (inclusive, ascending) and
        return the last `lookback_days` of them. Shared by get_closes (end=today)
        and get_closes_asof (end=an historical date). Raises RuntimeError on a
        missing key / failed request — never fabricates."""
        if not self.api_key:
            raise RuntimeError("POLYGON_API_KEY not set")

        url = (
            f"{self.base_url}/v2/aggs/ticker/{ticker}/range/1/day/"
            f"{start.isoformat()}/{end.isoformat()}"
            f"?adjusted=true&sort=asc&limit=5000&apiKey={self.api_key}"
        )
        results = self._request_json(url, f"aggs({ticker})").get("results", [])
        closes = [bar["c"] for bar in results if "c" in bar]
        return closes[-lookback_days:]

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        """POINT-IN-TIME adjusted closes: the last `lookback_days` trading-day
        closes on or before `end_date` (a date or ISO 'YYYY-MM-DD' string). Used by
        the OFFLINE backtest engine so a simulated day D sees only data available
        on/before D — no look-ahead. (Caveat: Polygon's adjusted=true back-adjusts
        for splits/dividends that occurred after D; this is the standard backtest
        convention but is a documented limitation.)

        This is purely additive — get_closes() (the live path) is unchanged.
        """
        end = _as_date(end_date)
        start = end - timedelta(days=int(lookback_days * 1.6) + 5)  # weekend/holiday buffer
        closes = self._aggs_closes(ticker, start, end, lookback_days)
        if not closes:
            log.warning(
                "[polygon] %s returned no closes as-of %s (check ticker/plan/range)",
                ticker,
                end.isoformat(),
            )
        return closes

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
        return self._request_json(url, f"get_news({ticker})").get("results", [])

    def get_minute_aggs(
        self,
        ticker: str,
        start_date,
        end_date,
        adjusted: bool = True,
        max_pages: int = 40,
    ) -> list[dict]:
        """ADDITIVE: 1-minute aggregate bars for [start_date, end_date] (inclusive, ascending),
        following Polygon's `next_url` pagination. Each bar is the raw aggs shape:
        {t (ms epoch, window start), o, h, l, c, v, vw, n}. Raises RuntimeError on a missing key /
        failed request -- never fabricates. Does not touch the daily/close methods.

        Massive/Polygon note: minute aggregates + 5y history + unlimited calls are on-plan; the
        historical-DEPTH 403 only affects far-back (2015-era) dates, not recent windows."""
        if not self.api_key:
            raise RuntimeError("POLYGON_API_KEY not set")
        start = _as_date(start_date).isoformat()
        end = _as_date(end_date).isoformat()
        url = (
            f"{self.base_url}/v2/aggs/ticker/{ticker}/range/1/minute/{start}/{end}"
            f"?adjusted={'true' if adjusted else 'false'}&sort=asc&limit=50000&apiKey={self.api_key}"
        )
        out: list[dict] = []
        for _ in range(max_pages):
            payload = self._request_json(url, f"minute_aggs({ticker})")
            out.extend(payload.get("results") or [])
            nxt = payload.get("next_url")
            if not nxt:
                break
            url = nxt if "apiKey=" in nxt else f"{nxt}&apiKey={self.api_key}"
        return out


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
