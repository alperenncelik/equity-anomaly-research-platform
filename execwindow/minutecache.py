"""execwindow/minutecache.py -- durable, error-guarded, resume-safe minute-bar cache.

Same style as microlite/barscache: an on-disk cache keyed by (ticker, window) with an explicit
genuine marker {"bars": [...]} (distinct from a poison bare-empty), an error guard so a failed
fetch is NEVER cached (which would permanently drop the name), a purge-on-start of empty/unreadable
entries, and a clean stop (MinuteFetchStopped, with a progress report) after sustained failures so
the run resumes across sessions. Polygon/Massive has unlimited calls, so the stop is for outages,
not quota. A genuine EMPTY result (a name with no minute data) is reported unavailable and is NOT
cached (errors/empties never cached).
"""

from __future__ import annotations

import json
import logging
import os

log = logging.getLogger(__name__)

MINUTE_CACHE_DIR = "data/execwindow_minute_cache"


class MinuteFetchStopped(Exception):
    """Raised for a clean, resume-safe stop after sustained fetch failures (outage)."""


def _safe(name: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(name))


def _cache_path(cache_dir: str, ticker: str, start: str, end: str) -> str:
    return os.path.join(cache_dir, f"{_safe(ticker)}_{start}_{end}.json")


def _load(path: str):
    """(found, bars). GENUINE = an explicit {"bars": [...]} with a NON-EMPTY list; anything else
    (missing / unreadable / null / bare-empty) is treated as absent so it refetches."""
    if not os.path.exists(path):
        return False, None
    try:
        with open(path) as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return False, None
    if isinstance(obj, dict) and isinstance(obj.get("bars"), list) and obj["bars"]:
        return True, obj["bars"]
    return False, None


def _store(path: str, bars: list, window: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"bars": bars, "window": window}, f)
    os.replace(tmp, path)


def purge_empty_minute_cache(cache_dir: str = MINUTE_CACHE_DIR) -> int:
    """Delete empty/zero-length/unreadable/null/bare-[] entries (outage poison). Returns count."""
    if not os.path.isdir(cache_dir):
        return 0
    purged = 0
    for name in os.listdir(cache_dir):
        if not name.endswith(".json"):
            continue
        path = os.path.join(cache_dir, name)
        found, _ = _load(path)
        if not found:
            try:
                os.remove(path)
            except OSError:
                pass
            purged += 1
    if purged:
        log.info("[execwindow-minute] purged %d empty/poisoned entries from %s", purged, cache_dir)
    return purged


class GuardedMinuteCache:
    """fetch(ticker) -> parsed minute bars (list). Cache hit returns instantly; a miss fetches via
    the client, caches ONLY a genuine non-empty result, reports a genuine-empty as [] WITHOUT
    caching, and on a fetch error does NOT cache and raises MinuteFetchStopped after
    `max_consecutive_failures` sustained failures (resume-safe)."""

    def __init__(
        self,
        client,
        start: str,
        end: str,
        parse,
        *,
        cache_dir: str = MINUTE_CACHE_DIR,
        max_consecutive_failures: int = 5,
    ) -> None:
        self.client = client
        self.start = start
        self.end = end
        self.parse = parse
        self.cache_dir = cache_dir
        self.max_consecutive_failures = int(max_consecutive_failures)
        self._consec = 0
        os.makedirs(cache_dir, exist_ok=True)

    def fetch(self, ticker: str):
        path = _cache_path(self.cache_dir, ticker, self.start, self.end)
        found, bars = _load(path)
        if found:
            return bars
        try:
            raw = self.client.get_minute_aggs(ticker, self.start, self.end)
        except Exception as e:  # noqa: BLE001 -- network/plan error: never cache, count, maybe stop
            self._consec += 1
            log.warning("[execwindow-minute] fetch failed for %s (%d/%d): %s", ticker, self._consec, self.max_consecutive_failures, e)
            if self._consec >= self.max_consecutive_failures:
                raise MinuteFetchStopped(
                    f"{self._consec} consecutive minute-fetch failures (last: {ticker}: {e}) -- clean stop; rerun to resume from cache"
                ) from e
            return None  # this-run failure: not cached, retried on a later run
        self._consec = 0
        parsed = self.parse(raw)
        if parsed:
            _store(path, parsed, {"start": self.start, "end": self.end})
            return parsed
        return []  # genuine empty (name has no minute data) -> unavailable, NOT cached

    def count_files(self) -> int:
        if not os.path.isdir(self.cache_dir):
            return 0
        return sum(1 for n in os.listdir(self.cache_dir) if n.endswith(".json"))
