"""
statarb/universe.py — the fixed liquid universe for the OFFLINE statarb backtest.

Loads a committed static list of ~500 US large-caps (data/statarb_universe.txt),
overridable with --universe-file. The list is a CURRENT-ISH snapshot, so it is
subject to SURVIVORSHIP BIAS (survivors only; no point-in-time index membership).
That caveat is printed in every summary — disclosed, never hidden — exactly like
the CANDIDATE_PAIRS caveat in the pairs backtest.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

# data/statarb_universe.txt, resolved relative to the repo root (this file lives
# in statarb/, so parent-of-parent is the root).
DEFAULT_UNIVERSE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "statarb_universe.txt",
)

# Printed in every summary, mirroring the pairs backtest's survivorship note.
SURVIVORSHIP_CAVEAT = (
    "Universe = fixed static large-cap list (survivorship bias: SURVIVORS only — "
    "delisted/acquired/removed names absent; index additions present throughout; "
    "no point-in-time membership)."
)
POINT_IN_TIME_CAVEAT = (
    "Point-in-time prices: factors/betas/s-scores on date D use only returns <= D "
    "(no look-ahead). A ticker without enough history on D is EXCLUDED that day "
    "(NaN), never forward-filled or fabricated."
)


def load_universe(path: str | None = None) -> list[str]:
    """Return the de-duplicated, upper-cased ticker list from `path` (default
    DEFAULT_UNIVERSE_FILE). Blank lines and '#' comments are ignored. Order is
    preserved (first occurrence wins). Raises FileNotFoundError if missing — a
    universe is required input, never fabricated."""
    p = path or DEFAULT_UNIVERSE_FILE
    with open(p) as f:
        raw = f.readlines()

    seen: set[str] = set()
    tickers: list[str] = []
    for line in raw:
        s = line.strip().upper()
        if not s or s.startswith("#"):
            continue
        # A universe file is one symbol per line; take the first whitespace token
        # defensively (ignore any trailing inline commentary).
        sym = s.split()[0]
        if sym not in seen:
            seen.add(sym)
            tickers.append(sym)

    if not tickers:
        raise ValueError(f"universe file {p} contained no tickers")
    log.info("[statarb] loaded %d tickers from %s", len(tickers), p)
    return tickers


def universe_caveats(n_tickers: int, source: str) -> list[str]:
    """The caveat lines to include in a run summary."""
    return [
        f"Universe: {n_tickers} tickers from {source}.",
        SURVIVORSHIP_CAVEAT,
        POINT_IN_TIME_CAVEAT,
    ]
