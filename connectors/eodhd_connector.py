"""
connectors/eodhd_connector.py

EODHD REST client — earnings calendar.

Holds the HTTP + normalization logic that previously lived inside
strategies/pead_strategy.py. Strategies now go through
connectors.market_data.MarketDataService instead of talking to EODHD directly.

The $59.99 "Fundamentals Data Feed" plan includes the calendar/earnings
endpoint (it does NOT include the EOD price endpoint).
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://eodhd.com/api"


def _safe_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class EODHDClient:
    """Low-level EODHD REST client. Dependency-injectable; reads EODHD_API_KEY
    from the environment unless an explicit key is provided."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 15,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("EODHD_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout

    def get_earnings_calendar(self, lookback_days: int) -> list[dict]:
        """
        Fetch earnings reports from the EODHD earnings calendar endpoint.

        Returns a normalized list of dicts with keys:
            ticker, actual_eps, consensus_eps, report_date, transcript_snippet
        (US equities only; the ".US" suffix is stripped). Returns [] on any error.
        """
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set — returning no earnings")
            return []

        from_date = (date.today() - timedelta(days=lookback_days)).isoformat()
        to_date = date.today().isoformat()
        url = (
            f"{self.base_url}/calendar/earnings"
            f"?from={from_date}&to={to_date}"
            f"&api_token={self.api_key}&fmt=json"
        )

        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            raw = resp.json().get("earnings", [])
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd] earnings fetch HTTP %s: %s", status, body)
            return []
        except requests.exceptions.RequestException as e:
            log.error("[eodhd] earnings request failed: %s", e)
            return []
        except ValueError as e:
            # JSON decode error — EODHD occasionally returns non-JSON on errors
            log.error("[eodhd] returned non-JSON response: %s", e)
            return []

        earnings: list[dict] = []
        for row in raw:
            code = row.get("code", "")
            # EODHD returns codes like "AAPL.US" — keep only US equities, strip suffix
            if not code.endswith(".US"):
                continue
            earnings.append(
                {
                    "ticker": code.replace(".US", ""),
                    "actual_eps": _safe_float(row.get("actual")),
                    "consensus_eps": _safe_float(row.get("estimate")),
                    # Revenue actual/estimate are present on some feeds/plans; default
                    # to None so PEAD's revenue-surprise term is skipped when absent.
                    "revenue_actual": _safe_float(row.get("revenue_actual")),
                    "revenue_estimate": _safe_float(row.get("revenue_estimate")),
                    "report_date": row.get("report_date", to_date),
                    "transcript_snippet": "",  # filled by a separate transcript fetch if available
                }
            )

        log.info("[eodhd] returned %d US earnings rows", len(earnings))
        return earnings

    def get_earnings_history(self, symbol: str, from_date: str, to_date: str) -> list[dict]:
        """HISTORICAL earnings for a SINGLE symbol over [from_date, to_date] via the
        EODHD calendar/earnings endpoint's `symbols` filter.

        Additive OFFLINE-audit helper (scripts/audit_pead_feasibility.py); the LIVE
        PEAD path still uses get_earnings_calendar(). Same EPS normalization, PLUS
        the fields a point-in-time audit needs: the announcement `report_date`, the
        fiscal-period `period_date`, and the before/after-market `timing`. Revenue
        actual/estimate are passed through when the plan/feed provides them (None
        otherwise — the $59.99 calendar feed is EPS-only). Returns [] on any error.
        """
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set — returning no earnings history")
            return []

        sym = symbol if "." in symbol else f"{symbol}.US"
        url = (
            f"{self.base_url}/calendar/earnings"
            f"?from={from_date}&to={to_date}"
            f"&symbols={sym}&api_token={self.api_key}&fmt=json"
        )
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            raw = resp.json().get("earnings", [])
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd] earnings-history HTTP %s for %s: %s", status, sym, body)
            return []
        except requests.exceptions.RequestException as e:
            log.error("[eodhd] earnings-history request failed for %s: %s", sym, e)
            return []
        except ValueError as e:
            log.error("[eodhd] earnings-history non-JSON for %s: %s", sym, e)
            return []

        out: list[dict] = []
        for row in raw:
            code = str(row.get("code", ""))
            out.append(
                {
                    "ticker": code.replace(".US", ""),
                    "report_date": row.get("report_date"),  # announcement date
                    "period_date": row.get("date"),  # fiscal-period end
                    "timing": row.get("before_after_market"),  # BeforeMarket/AfterMarket/None
                    "actual_eps": _safe_float(row.get("actual")),
                    "consensus_eps": _safe_float(row.get("estimate")),
                    "revenue_actual": _safe_float(row.get("revenue_actual")),
                    "revenue_estimate": _safe_float(row.get("revenue_estimate")),
                }
            )
        log.info(
            "[eodhd] %s: %d historical earnings rows %s..%s", sym, len(out), from_date, to_date
        )
        return out

    def get_fundamentals(self, ticker: str) -> dict:
        """
        Fetch a small normalized slice of EODHD fundamentals for a ticker:
            {market_cap, profit_margin, pe_ratio, sector}
        Used by PEAD's fundamental filters and by risk sector classification.
        `sector` prefers the GICS sector (General::GicSector), falling back to
        EODHD's General::Sector, else None. Returns {} on any error or missing
        data (e.g. the endpoint is not in the current plan), so callers degrade
        gracefully rather than failing.
        """
        if not self.api_key:
            return {}

        url = f"{self.base_url}/fundamentals/{ticker}.US?api_token={self.api_key}&fmt=json"
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json() or {}
        except requests.exceptions.RequestException as e:
            log.debug("[eodhd] fundamentals fetch failed for %s: %s", ticker, e)
            return {}
        except ValueError as e:
            log.debug("[eodhd] fundamentals non-JSON for %s: %s", ticker, e)
            return {}

        highlights = payload.get("Highlights", {}) or {}
        general = payload.get("General", {}) or {}
        sector = general.get("GicSector") or general.get("Sector") or None

        return {
            "market_cap": _safe_float(highlights.get("MarketCapitalization")),
            "profit_margin": _safe_float(highlights.get("ProfitMargin")),
            "pe_ratio": _safe_float(highlights.get("PERatio")),
            "sector": str(sector) if sector else None,
        }
