"""
backtest/cache.py — OFFLINE on-disk cache for point-in-time price pulls.

DiskCachedPriceProvider WRAPS any object exposing get_closes_asof / get_closes
(the PriceProvider Protocol — e.g. MarketDataService) and memoizes each result to
a human-inspectable JSON file, so repeated backtest runs don't re-hit Polygon.

OFFLINE / dev-only: constructed ONLY in scripts/backtest_pairs.py — the live
scheduler/engine never imports it, so live trading is unaffected. Additive: the
wrapped provider is unchanged; any method other than the two cached ones is
transparently proxied through.

Storage (lazy dirs), one file per key:
    <cache_dir>/<ticker>/<end_date>_<lookback>.json   # get_closes_asof
    <cache_dir>/<ticker>/closes_<lookback>.json       # get_closes
The file holds the native-float close list, e.g. [101.2, 101.9]. A None/empty
provider result is persisted as JSON `null` (a sentinel) so a known-missing as-of
date is not refetched — yet stays DISTINGUISHABLE from "not cached" (no file).
Stdlib json + os only; native floats / JSON-safe.
"""

from __future__ import annotations

import json
import logging
import os

log = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = "data/backtest_cache"


class DiskCachedPriceProvider:
    def __init__(self, wrapped, cache_dir: str = DEFAULT_CACHE_DIR) -> None:
        self._wrapped = wrapped
        self.cache_dir = cache_dir
        self.hits = 0
        self.misses = 0

    # ── key → path ───────────────────────────────────────────────────────────
    def _path(self, ticker: str, name: str) -> str:
        safe = str(ticker).replace("/", "_").replace(os.sep, "_")
        return os.path.join(self.cache_dir, safe, name)

    # ── load / store ─────────────────────────────────────────────────────────
    def _load(self, path: str):
        """Return (found, value). found=False → not cached (no/unreadable file);
        found=True with value=[] is the cached empty/None sentinel."""
        if not os.path.exists(path):
            return False, None
        try:
            with open(path) as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("[backtest-cache] unreadable %s (%s) — refetching", path, e)
            return False, None
        if raw is None:
            return True, []  # cached empty sentinel
        return True, [float(x) for x in raw]

    def _store(self, path: str, value) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        payload = None if not value else [float(x) for x in value]
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(payload, f)
        os.replace(tmp, path)  # atomic — a crash mid-write never leaves a partial file

    # -- raw-JSON load/store (bars: dict rows, not float lists) ----------------
    def _load_raw(self, path: str):
        if not os.path.exists(path):
            return False, None
        try:
            with open(path) as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("[backtest-cache] unreadable %s (%s) -- refetching", path, e)
            return False, None
        return True, ([] if raw is None else raw)

    def _store_raw(self, path: str, value) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        payload = None if not value else value
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(payload, f)
        os.replace(tmp, path)

    # ── cached PriceProvider methods ─────────────────────────────────────────
    def get_bars_asof(self, ticker: str, end_date, lookback_days: int = 60):
        """Cached raw daily bars (incl. VOLUME): the full provider payload is
        persisted, so volume stays in the cached payload even before anything
        consumes it. Provider without bars support -> [] (unavailable, not
        fabricated)."""
        fetch = getattr(self._wrapped, "get_bars_asof", None)
        if fetch is None:
            log.warning("[backtest-cache] wrapped provider has no get_bars_asof -- returning []")
            return []
        path = self._path(ticker, f"bars_{end_date}_{lookback_days}.json")
        found, val = self._load_raw(path)
        if found:
            self.hits += 1
            return val
        self.misses += 1
        result = fetch(ticker, end_date, lookback_days)
        self._store_raw(path, result)
        return list(result) if result else []

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60):
        path = self._path(ticker, f"{end_date}_{lookback_days}.json")
        found, val = self._load(path)
        if found:
            self.hits += 1
            return val
        self.misses += 1
        result = self._wrapped.get_closes_asof(ticker, end_date, lookback_days)
        self._store(path, result)
        return list(result) if result else []

    def get_closes(self, ticker: str, lookback_days: int = 60):
        path = self._path(ticker, f"closes_{lookback_days}.json")
        found, val = self._load(path)
        if found:
            self.hits += 1
            return val
        self.misses += 1
        result = self._wrapped.get_closes(ticker, lookback_days)
        self._store(path, result)
        return list(result) if result else []

    # ── transparent proxy for everything else the engine may call ─────────────
    def __getattr__(self, name: str):
        # Only reached for attributes not set on the instance (so not _wrapped,
        # cache_dir, hits, misses) — delegate to the wrapped provider.
        return getattr(self.__dict__["_wrapped"], name)

    # ── introspection ────────────────────────────────────────────────────────
    def count_files(self) -> int:
        total = 0
        for _root, _dirs, files in os.walk(self.cache_dir):
            total += sum(1 for f in files if f.endswith(".json"))
        return total

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "files": self.count_files()}


def wrap_if_enabled(provider, cache_dir: str = DEFAULT_CACHE_DIR, enabled: bool = True):
    """Return a DiskCachedPriceProvider wrapping `provider`, or `provider`
    unchanged when caching is disabled (--no-cache). Keeps the wiring decision in
    one testable place.

    If the provider declares a non-polygon `price_asof_tag` (the additive
    backtest price source + adjustment mode, e.g. "eodhd_split_only"), the
    DEFAULT cache dir gets a `_<tag>` suffix so files fetched under a different
    source OR adjustment mode can never be served for one another. The
    historical polygon layout (tag "polygon") is byte-for-byte unchanged."""
    if not enabled:
        return provider
    tag = str(
        getattr(provider, "price_asof_tag", None)
        or getattr(provider, "price_asof_source", "polygon")
        or "polygon"
    ).lower()
    if cache_dir == DEFAULT_CACHE_DIR and tag != "polygon":
        cache_dir = f"{DEFAULT_CACHE_DIR}_{tag}"
    return DiskCachedPriceProvider(provider, cache_dir)
