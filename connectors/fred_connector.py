"""
connectors/fred_connector.py

FRED (Federal Reserve Economic Data) REST client.

Holds the HTTP logic that previously lived inside strategies/macro_regime.py.
Strategies now go through connectors.market_data.MarketDataService.

FRED free API: https://fred.stlouisfed.org/docs/api/fred/
"""

from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://api.stlouisfed.org/fred"


class FREDClient:
    """Low-level FRED REST client. Dependency-injectable; reads FRED_API_KEY
    from the environment unless an explicit key is provided."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 10,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("FRED_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout

    def get_series_latest(self, series_id: str, fallback: float = 0.0) -> float:
        """
        Fetch the most recent observation of a FRED series.
        Falls back to `fallback` on any error or missing data.
        """
        if not self.api_key:
            log.warning("[fred] FRED_API_KEY not set — using fallback for %s", series_id)
            return fallback

        url = (
            f"{self.base_url}/series/observations"
            f"?series_id={series_id}"
            f"&api_key={self.api_key}"
            "&file_type=json"
            "&sort_order=desc"
            "&limit=1"
        )
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            observations = resp.json().get("observations", [])
            if not observations:
                return fallback
            value = observations[0].get("value", ".")
            return float(value) if value != "." else fallback
        except Exception as e:
            log.warning("[fred] fetch failed for %s: %s — using fallback", series_id, e)
            return fallback
