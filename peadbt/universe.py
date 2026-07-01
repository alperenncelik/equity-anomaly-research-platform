"""peadbt/universe.py — the committed liquid universe for the OFFLINE PEAD backtest.

Loads the sector-diverse ~30-name list sampled by the PEAD data audit
(data/pead_universe.txt), overridable with --universe-file. The list is a
current-ish snapshot → SURVIVORSHIP BIAS (survivors only; no point-in-time index
membership), disclosed in every summary exactly like the statarb/pairs backtests.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

# data/pead_universe.txt, resolved from the repo root (this file lives in peadbt/).
DEFAULT_UNIVERSE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "pead_universe.txt",
)

SURVIVORSHIP_CAVEAT = (
    "Universe = fixed audit sample (survivorship bias: SURVIVORS only — delisted/"
    "acquired names absent; no point-in-time index membership)."
)
POINT_IN_TIME_CAVEAT = (
    "Point-in-time: entry/mark on day D use only get_closes_asof(<=D); direction "
    "uses only the report-date EPS surprise — no look-ahead. An event without a "
    "tradable close is EXCLUDED, never fabricated."
)
EPS_ONLY_CAVEAT = (
    "EPS-surprise only: the EODHD calendar feed carries no revenue (audit-confirmed), "
    "so this measures the base EPS drift edge — no revenue/fundamental/sentiment "
    "filters and no ML."
)


def load_universe(path: str | None = None) -> list[str]:
    """De-duplicated, upper-cased tickers from `path` (default DEFAULT_UNIVERSE_FILE).
    Blank lines and '#' comments ignored; first-occurrence order preserved. Raises
    FileNotFoundError if missing — a universe is required input, never fabricated."""
    p = path or DEFAULT_UNIVERSE_FILE
    with open(p) as f:
        raw = f.readlines()

    seen: set[str] = set()
    tickers: list[str] = []
    for line in raw:
        s = line.strip().upper()
        if not s or s.startswith("#"):
            continue
        sym = s.split()[0]  # one symbol per line; ignore any inline commentary
        if sym not in seen:
            seen.add(sym)
            tickers.append(sym)

    if not tickers:
        raise ValueError(f"universe file {p} contained no tickers")
    log.info("[peadbt] loaded %d tickers from %s", len(tickers), p)
    return tickers
