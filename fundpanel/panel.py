"""fundpanel/panel.py -- PIT (point-in-time) fundamentals panel. OFFLINE, dev-only;
never imported by the scheduler or the live pipeline.

Assembles per-ticker quarterly fundamentals rows (from
EODHDClient.get_fundamentals_history) into a survivorship-free panel keyed by
(ticker, knowable_date) and answers a LEAK-GUARDED as-of query: the most recent
quarter whose knowable_date <= the query date, and NOTHING later. This as_of()
is THE look-ahead guard -- pure, deterministic and unit-tested.

knowable_date (the PIT anchor):
  * the REAL filing_date when EODHD provides one (is_proxy = False);
  * else a LABELLED proxy = period_end + FUNDAMENTALS_REPORTING_LAG_DAYS calendar
    days (config.settings.fundamentals_reporting_lag_days), with is_proxy = True,
    so a quarter without a known filing date only becomes visible after a
    conservative lag and can be audited / excluded downstream.
A row with neither a filing_date nor a valid period_end cannot be anchored in
time and is DROPPED (logged) -- never fabricated.

Survivorship-free by construction: build the panel over pituniverse membership's
all_names() (delisted names included). Pure + network-free + deterministic;
native floats / JSON-safe (period/knowable dates are ISO strings).
"""

from __future__ import annotations

import bisect
import logging
from datetime import date, timedelta
from typing import Callable, Iterable, Optional

log = logging.getLogger(__name__)


def _as_iso(value) -> str:
    """A date or ISO-ish string -> 'YYYY-MM-DD'."""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _add_days(iso_date: str, days: int) -> Optional[str]:
    try:
        return (date.fromisoformat(iso_date) + timedelta(days=int(days))).isoformat()
    except (ValueError, TypeError):
        return None


def knowable_date(row: dict, lag_days: int) -> tuple[Optional[str], bool]:
    """(knowable_date_iso, is_proxy) for one quarterly row.

    Real filing_date -> (filing_date, False). Missing filing_date but a valid
    period_end -> (period_end + lag_days, True). Neither -> (None, False): the row
    cannot be anchored and the caller drops it."""
    filing = row.get("filing_date")
    if filing:
        return _as_iso(filing), False
    period_end = row.get("period_end_date")
    if period_end:
        proxy = _add_days(_as_iso(period_end), lag_days)
        if proxy is not None:
            return proxy, True
    return None, False


def _default_lag_days() -> int:
    from config.settings import get_settings

    return int(get_settings().fundamentals_reporting_lag_days)


class FundamentalsPanel:
    """Per-ticker quarterly fundamentals indexed by knowable_date for as-of lookup.

    Construct from {ticker: [row, ...]} where each row is a
    get_fundamentals_history() dict. lag_days defaults to the committed config
    value. Each stored row is enriched with `ticker`, `knowable_date`, and
    `filing_date_is_proxy`.
    """

    def __init__(
        self, rows_by_ticker: dict[str, list[dict]], lag_days: Optional[int] = None
    ) -> None:
        self.lag_days = int(lag_days) if lag_days is not None else _default_lag_days()
        self._rows: dict[str, list[dict]] = {}
        self._kd: dict[str, list[str]] = {}  # parallel knowable_date index per ticker
        for ticker, rows in rows_by_ticker.items():
            enriched: list[dict] = []
            for r in rows or []:
                kd, is_proxy = knowable_date(r, self.lag_days)
                if kd is None:
                    log.debug(
                        "[fundpanel] %s: dropping unanchorable quarter %r (no filing_date/period_end)",
                        ticker,
                        r.get("period_end_date"),
                    )
                    continue
                out = dict(r)
                out["ticker"] = ticker
                out["knowable_date"] = kd
                out["filing_date_is_proxy"] = is_proxy
                enriched.append(out)
            # Deterministic order: by knowable_date, then fiscal period end.
            enriched.sort(key=lambda x: (x["knowable_date"], str(x["period_end_date"])))
            self._rows[ticker] = enriched
            self._kd[ticker] = [x["knowable_date"] for x in enriched]

    def tickers(self) -> list[str]:
        return sorted(self._rows)

    def rows_for(self, ticker: str) -> list[dict]:
        """All enriched rows for a ticker (ascending by knowable_date); copies."""
        return [dict(r) for r in self._rows.get(ticker, [])]

    def as_of(self, ticker: str, as_of_date) -> Optional[dict]:
        """The most recent quarter for `ticker` whose knowable_date <= as_of_date,
        or None if the ticker is unknown or nothing was knowable yet. THE leak
        guard: a row with knowable_date > as_of_date is never returned."""
        rows = self._rows.get(ticker)
        if not rows:
            return None
        key = _as_iso(as_of_date)
        i = bisect.bisect_right(self._kd[ticker], key) - 1
        return dict(rows[i]) if i >= 0 else None

    def as_of_frame(self, tickers: Iterable[str], as_of_date) -> dict[str, Optional[dict]]:
        """Vectorized as-of: {ticker: as_of(ticker, date) or None} for each ticker."""
        return {t: self.as_of(t, as_of_date) for t in tickers}


def build_panel(
    fetch_fn: Callable[[str], list[dict]],
    tickers: Iterable[str],
    lag_days: Optional[int] = None,
) -> FundamentalsPanel:
    """Assemble a panel by calling fetch_fn(ticker) for each ticker (e.g.
    EODHDClient.get_fundamentals_history). A per-ticker fetch failure degrades to
    [] (logged) rather than aborting the build -- never fabricated. Pass a
    survivorship-free ticker set (see build_panel_from_membership) for PIT use."""
    rows_by_ticker: dict[str, list[dict]] = {}
    for t in tickers:
        try:
            rows_by_ticker[t] = fetch_fn(t) or []
        except Exception as e:  # a bad ticker must not sink the whole panel
            log.error("[fundpanel] fetch failed for %s: %s -- empty", t, e)
            rows_by_ticker[t] = []
    return FundamentalsPanel(rows_by_ticker, lag_days=lag_days)


def build_panel_from_membership(
    fetch_fn: Callable[[str], list[dict]],
    membership,
    lag_days: Optional[int] = None,
) -> FundamentalsPanel:
    """Survivorship-free panel over a pituniverse membership: fetch every name in
    membership.all_names() (delisted INCLUDED), so the panel is not biased toward
    names still listed today."""
    return build_panel(fetch_fn, sorted(membership.all_names()), lag_days=lag_days)
