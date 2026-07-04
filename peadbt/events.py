"""peadbt/events.py — earnings-event loading for the OFFLINE PEAD backtest.

Turns raw EODHD earnings rows into gated EarningsEvents (EPS % surprise + entry
timing), REUSING the live strategy's rules so the backtest can only ever trade what
strategies.pead_strategy would:

  * surprise + honesty gates  → strategies.pead_strategy._eps_surprise VERBATIM
    (actual==0 placeholder, consensus==0/None, actual==None, |surprise|>max_abs all
    return None → the event is EXCLUDED, never guessed);
  * entry timing (NO look-ahead) → BeforeMarket reports are actionable at THAT day's
    close; AfterMarket / unknown only at the NEXT trading day's close.

build_events() is PURE (testable on synthetic rows); fetch_earnings() holds the only
network call, memoized to an on-disk cache so reruns are network-free.
"""

from __future__ import annotations

import bisect
import json
import logging
import os
from dataclasses import dataclass
from datetime import date

from strategies.pead_strategy import _eps_surprise

log = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = "data/pead_backtest_cache"


def is_before_market(timing) -> bool:
    """True only when EODHD explicitly says the report is BeforeMarket. AfterMarket
    and unknown/None both fall to the conservative next-day-close branch."""
    return timing == "BeforeMarket"


@dataclass
class EarningsEvent:
    ticker: str
    report_date: date  # announcement date (parsed; unparseable rows are dropped)
    before_market: bool  # True → tradable at report_date's close; else next close
    timing_known: bool  # whether EODHD gave BeforeMarket/AfterMarket (for reporting)
    actual_eps: float
    consensus_eps: float
    surprise: float  # signed EPS % surprise, already gated/plausible (never None here)

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "report_date": self.report_date.isoformat(),
            "before_market": self.before_market,
            "timing_known": self.timing_known,
            "actual_eps": self.actual_eps,
            "consensus_eps": self.consensus_eps,
            "surprise": round(float(self.surprise), 6),
        }


def build_events(
    rows_by_ticker: dict[str, list[dict]],
    max_abs: float,
    start: str,
    end: str,
) -> list[EarningsEvent]:
    """Gate + normalize raw rows into EarningsEvents whose report_date is a valid
    ISO date within [start, end]. PURE: no network, no fabrication — a row failing
    any honesty gate is simply omitted. Sorted by (report_date, ticker)."""
    lo = date.fromisoformat(start)
    hi = date.fromisoformat(end)
    out: list[EarningsEvent] = []
    for ticker in sorted(rows_by_ticker):
        for row in rows_by_ticker[ticker]:
            rd_raw = row.get("report_date")
            try:
                rd = date.fromisoformat(str(rd_raw))
            except (TypeError, ValueError):
                continue  # unparseable/missing announcement date → cannot time → drop
            if rd < lo or rd > hi:
                continue
            # EXACT live-strategy surprise + honesty gates (None → excluded).
            surprise = _eps_surprise(row.get("actual_eps"), row.get("consensus_eps"), max_abs)
            if surprise is None:
                continue
            timing = row.get("timing")
            out.append(
                EarningsEvent(
                    ticker=str(row.get("ticker") or ticker),
                    report_date=rd,
                    before_market=is_before_market(timing),
                    timing_known=timing in ("BeforeMarket", "AfterMarket"),
                    actual_eps=float(row["actual_eps"]),
                    consensus_eps=float(row["consensus_eps"]),
                    surprise=float(surprise),
                )
            )
    out.sort(key=lambda e: (e.report_date, e.ticker))
    log.info("[peadbt] built %d gated events from %d tickers", len(out), len(rows_by_ticker))
    return out


def entry_index(report_date: date, before_market: bool, dates: list[date]) -> int | None:
    """Index into the sorted business-day list `dates` of the first tradable CLOSE
    with NO look-ahead:
      * BeforeMarket → first business day ON/AFTER report_date (info public pre-open);
      * AfterMarket / unknown → first business day STRICTLY AFTER report_date.
    Returns None when no such day falls within `dates` (event un-enterable in range).
    """
    idx = (
        bisect.bisect_left(dates, report_date)
        if before_market
        else bisect.bisect_right(dates, report_date)
    )
    return idx if idx < len(dates) else None


# ── network fetch (script-only; the engine/tests take pre-built events) ────────


def _cache_path(cache_dir: str, ticker: str, start: str, end: str) -> str:
    safe = str(ticker).replace("/", "_").replace(os.sep, "_")
    return os.path.join(cache_dir, f"{safe}_{start}_{end}.json")


def fetch_earnings(
    client,
    tickers: list[str],
    start: str,
    end: str,
    cache_dir: str = DEFAULT_CACHE_DIR,
    use_cache: bool = True,
) -> tuple[dict[str, list[dict]], dict]:
    """Fetch raw earnings rows per ticker via client.get_earnings_history, memoized
    to an on-disk JSON cache (one file per ticker/window) so reruns are network-free.
    A None/empty pull is persisted as [] (a real answer), distinguishable from
    'not cached' (no file). Returns (rows_by_ticker, {hits, misses, empty})."""
    rows_by_ticker: dict[str, list[dict]] = {}
    hits = misses = empty = 0
    for t in tickers:
        path = _cache_path(cache_dir, t, start, end)
        rows = None
        if use_cache and os.path.exists(path):
            try:
                with open(path) as f:
                    rows = json.load(f)
                hits += 1
            except (OSError, ValueError):
                rows = None  # unreadable → refetch
        if rows is None:
            rows = client.get_earnings_history(t, start, end)
            misses += 1
            if use_cache:
                os.makedirs(cache_dir, exist_ok=True)
                tmp = path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(rows, f)
                os.replace(tmp, path)
        if not rows:
            empty += 1
        rows_by_ticker[t] = rows or []
    return rows_by_ticker, {"hits": hits, "misses": misses, "empty": empty}
