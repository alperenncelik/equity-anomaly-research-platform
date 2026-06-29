"""
risk/sectors.py

Lightweight ticker → sector map for sector-exposure limits.

Kept deliberately small and dependency-free (the trading universe is the pairs
candidates plus whatever PEAD surfaces). Unmapped tickers resolve to "Unknown"
and are intentionally excluded from sector limits rather than lumped together,
so an unrecognised symbol never causes a spurious breach.
"""
from __future__ import annotations

UNKNOWN = "Unknown"

SECTOR_MAP: dict[str, str] = {
    # Financials
    "GS": "Financials", "MS": "Financials", "JPM": "Financials", "BAC": "Financials",
    "C": "Financials", "WFC": "Financials",
    # Energy
    "XOM": "Energy", "CVX": "Energy", "COP": "Energy",
    # Technology
    "NVDA": "Technology", "AMD": "Technology", "AAPL": "Technology",
    "MSFT": "Technology", "INTC": "Technology", "AVGO": "Technology",
    # Consumer Staples
    "KO": "Consumer Staples", "PEP": "Consumer Staples", "PG": "Consumer Staples",
    # Communication Services
    "META": "Communication Services", "GOOGL": "Communication Services",
    "GOOG": "Communication Services", "NFLX": "Communication Services",
    # Consumer Discretionary
    "AMZN": "Consumer Discretionary", "TSLA": "Consumer Discretionary",
}


def sector_of(ticker: str) -> str:
    """Return the sector for a ticker, or "Unknown" if unmapped."""
    return SECTOR_MAP.get(ticker.upper(), UNKNOWN)
