"""
risk/sectors.py

Ticker → sector resolution for sector-exposure limits.

A small static map covers the pairs universe (fast, no I/O). For dynamic names
PEAD surfaces that aren't in the map, sector_of() falls back to the issuer's
GICS sector from cached fundamentals (connectors.market_data → EODHD), so those
tickers are classified and counted against sector caps instead of escaping as
"Unknown". The fundamentals lookup is the same daily-cached call PEAD already
makes — no extra API calls. Only genuinely unresolved names stay "Unknown" and
are excluded from limits so an unrecognised symbol never causes a spurious breach.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

UNKNOWN = "Unknown"

SECTOR_MAP: dict[str, str] = {
    # Financials
    "GS": "Financials",
    "MS": "Financials",
    "JPM": "Financials",
    "BAC": "Financials",
    "C": "Financials",
    "WFC": "Financials",
    "USB": "Financials",
    "PNC": "Financials",
    # Energy
    "XOM": "Energy",
    "CVX": "Energy",
    "COP": "Energy",
    "EOG": "Energy",
    "SLB": "Energy",
    "HAL": "Energy",
    # Technology
    "NVDA": "Technology",
    "AMD": "Technology",
    "AAPL": "Technology",
    "MSFT": "Technology",
    "INTC": "Technology",
    "AVGO": "Technology",
    "QCOM": "Technology",
    "ADBE": "Technology",
    "CRM": "Technology",
    # Consumer Staples
    "KO": "Consumer Staples",
    "PEP": "Consumer Staples",
    "PG": "Consumer Staples",
    "CL": "Consumer Staples",
    "WMT": "Consumer Staples",
    "COST": "Consumer Staples",
    # Communication Services
    "META": "Communication Services",
    "GOOGL": "Communication Services",
    "GOOG": "Communication Services",
    "NFLX": "Communication Services",
    "VZ": "Communication Services",
    "T": "Communication Services",
    # Health Care
    "PFE": "Health Care",
    "MRK": "Health Care",
    "ABBV": "Health Care",
    "BMY": "Health Care",
    "UNH": "Health Care",
    "CVS": "Health Care",
    # Consumer Discretionary
    "AMZN": "Consumer Discretionary",
    "TSLA": "Consumer Discretionary",
    "HD": "Consumer Discretionary",
    "LOW": "Consumer Discretionary",
    "MCD": "Consumer Discretionary",
    "SBUX": "Consumer Discretionary",
}


def sector_of(ticker: str, provider: object | None = None) -> str:
    """
    Resolve a ticker's sector.

    Static map first (fast, no I/O); for unmapped tickers, fall back to the
    issuer's sector from `provider.get_fundamentals(ticker)` (cached daily) when
    a provider is supplied. Returns "Unknown" only when neither resolves.
    """
    t = ticker.upper()
    mapped = SECTOR_MAP.get(t)
    if mapped:
        return mapped

    if provider is not None and hasattr(provider, "get_fundamentals"):
        try:
            sector = (provider.get_fundamentals(t) or {}).get("sector")
        except Exception as e:
            log.debug("[sectors] fundamentals sector lookup failed for %s: %s", t, e)
            sector = None
        if sector:
            return str(sector)

    return UNKNOWN
