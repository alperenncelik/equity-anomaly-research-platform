"""surprise/pricecache.py -- durable, quota-aware EODHD price wrapper for the multi-day
surprise backtest.

The reduced-H3 event-driven run must price a 2015+ backtest across MULTIPLE DAYS:
  * Polygon's plan returns HTTP 403 for historical timeframes, so it cannot price 2015+;
  * EODHD's 100k/day quota cannot cover the whole run in one day.

So event-window prices come from EODHD, cached DURABLY on disk (historical as-of prices never
change -> effectively-infinite TTL -> cached entries survive across days), and the run is made
resume-safe: a rerun serves cached prices and fetches only what is missing until the study
completes. The key correctness guard: EODHD's price provider SWALLOWS HTTP errors and returns
[] (never raises), so a 402 is indistinguishable from a genuine empty at the disk-cache layer
and would be cached as a permanent null (poison). We detect the 402/connection error at the
SESSION level and RAISE before the disk cache stores it, so a quota-error name is left uncached
and retried next day; only genuine data is cached. Sustained quota errors trigger a clean
QuotaExhausted stop with a progress report instead of a flood of tracebacks.

Additive, scoped to this research runner; qualfactor/, peadmc/, ledger and params untouched.
"""

from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)

DEFAULT_MAX_CONSECUTIVE_QUOTA_ERRORS = 20
SURPRISE_PRICE_CACHE_DIR = "data/surprise_price_cache"


class QuotaExhausted(Exception):
    """Raised after N consecutive EODHD quota (402) / connection errors, so the runner can stop
    cleanly and resume after the quota resets (midnight GMT)."""


class _PriceFetchError(Exception):
    """Internal: a single price fetch hit a 402/connection error, so it must NOT be cached."""


class QuotaTrackingSession(requests.Session):
    """A requests.Session that flags, per fetch, whether a call hit a quota/error condition --
    the side channel that lets a wrapper tell a genuine empty apart from a swallowed HTTP error
    (both the EODHD price and fundamentals providers catch the error and return []). Two flags:
      * `quota_flag`  -- a quota (402) / rate-limit (429) response (used by the price path);
      * `error_flag`  -- ANY connection/timeout error or non-2xx response (used by the
        fundamentals path, where an outage read/connect timeout must not be cached as empty)."""

    def __init__(self) -> None:
        super().__init__()
        self.quota_flag = False
        self.error_flag = False

    def reset_quota_flag(self) -> None:
        self.quota_flag = False

    def reset_flags(self) -> None:
        self.quota_flag = False
        self.error_flag = False

    def get(self, url, **kwargs):  # type: ignore[override]
        try:
            resp = super().get(url, **kwargs)
        except requests.exceptions.RequestException:
            self.quota_flag = True
            self.error_flag = True  # connection / read / connect timeout
            raise
        sc = getattr(resp, "status_code", None)
        if sc in (402, 429):
            self.quota_flag = True
        if sc is None or not (200 <= int(sc) < 300):
            self.error_flag = True  # any non-2xx (incl. 402/429/5xx)
        return resp


class RaiseOn402:
    """Wrap a price provider so a fetch during which the session flagged a 402/connection error
    RAISES _PriceFetchError instead of returning [] -- so the disk cache never persists an
    error-empty (poison). A genuine empty (no flag) passes through and IS cached."""

    def __init__(self, wrapped, session: QuotaTrackingSession) -> None:
        self._wrapped = wrapped
        self._session = session

    def _guarded(self, fn, *args):
        self._session.reset_quota_flag()
        result = fn(*args)
        if self._session.quota_flag:
            raise _PriceFetchError()
        return result

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        return self._guarded(self._wrapped.get_closes_asof, ticker, end_date, lookback_days)

    def get_bars_asof(self, ticker, end_date, lookback_days=60):
        return self._guarded(self._wrapped.get_bars_asof, ticker, end_date, lookback_days)

    def get_closes(self, ticker, lookback_days=60):
        return self._guarded(self._wrapped.get_closes, ticker, lookback_days)

    def __getattr__(self, name):
        return getattr(self.__dict__["_wrapped"], name)


class QuotaGuard:
    """Wrap the (disk-cached) provider so a quota/connection error (_PriceFetchError) is counted:
    below `max_consecutive` it returns [] (the engine carries the position that run, and the
    entry is NOT cached because the inner fetch raised); at `max_consecutive` CONSECUTIVE errors
    it raises QuotaExhausted for a clean stop + resume. Any success (incl. a genuine empty served
    from cache or the provider) resets the counter."""

    def __init__(self, wrapped, max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_QUOTA_ERRORS) -> None:
        self._wrapped = wrapped
        self.max_consecutive = int(max_consecutive)
        self.consecutive = 0
        self.quota_errors = 0

    def _guarded(self, fn, *args):
        try:
            result = fn(*args)
        except _PriceFetchError:
            self.consecutive += 1
            self.quota_errors += 1
            if self.consecutive >= self.max_consecutive:
                raise QuotaExhausted(
                    f"{self.consecutive} consecutive EODHD quota/connection errors"
                ) from None
            return []
        self.consecutive = 0
        return result

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        return self._guarded(self._wrapped.get_closes_asof, ticker, end_date, lookback_days)

    def get_bars_asof(self, ticker, end_date, lookback_days=60):
        return self._guarded(self._wrapped.get_bars_asof, ticker, end_date, lookback_days)

    def get_closes(self, ticker, lookback_days=60):
        return self._guarded(self._wrapped.get_closes, ticker, lookback_days)

    def __getattr__(self, name):
        return getattr(self.__dict__["_wrapped"], name)


def build_durable_price_provider(
    adjustment: str = "total_return",
    cache_dir: str = SURPRISE_PRICE_CACHE_DIR,
    max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_QUOTA_ERRORS,
):
    """(md, price_cache): the EODHD price provider wrapped with the poison-guarded RAISE-on-402
    layer, a DURABLE on-disk cache (backtest.cache -- one file per as-of key, NO TTL, so cached
    entries survive across days for a multi-day resume), and the QuotaGuard clean-stop layer.
    A dedicated cache dir scopes this to THIS runner (not the shared/live cache). Network only
    on a cache miss."""
    from backtest.cache import wrap_if_enabled
    from connectors.eodhd_connector import EODHDPriceProvider

    session = QuotaTrackingSession()
    eodhd = EODHDPriceProvider(session=session, adjustment=adjustment)
    price_cache = wrap_if_enabled(RaiseOn402(eodhd, session), cache_dir=cache_dir, enabled=True)
    md = QuotaGuard(price_cache, max_consecutive=max_consecutive)
    return md, price_cache
