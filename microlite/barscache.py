"""microlite/barscache.py -- durable, outage-guarded daily-OHLCV bars cache (resume-safe).

Mirrors surprise/fundcache.py for daily bars: a per-ticker on-disk cache with an effectively-
infinite TTL (historical bars never change, so cached entries survive across days), an error
guard so a read/connect timeout / 402 / non-200 during a fetch is NEVER cached as empty (which
would permanently drop the name), an explicit genuine marker {"bars": [...]} distinct from a
bare-empty poison entry, a purge-on-start, a bounded retry with exponential backoff at a raised
timeout, and a clean QuotaExhausted stop on sustained failure so the run resumes across days and
fetches only what is missing.

Additive, scoped to this runner; qualfactor/ + peadmc/ untouched.
"""

from __future__ import annotations

import json
import logging
import os
import time

from surprise.pricecache import QuotaExhausted, QuotaTrackingSession

log = logging.getLogger(__name__)

MICROLITE_BARS_CACHE_DIR = "data/microlite_bars_cache"
BARS_TIMEOUT_SECONDS = 30
DEFAULT_MAX_CONSECUTIVE_FAILURES = 20
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_BASE = 1.0


def _cache_path(cache_dir: str, ticker: str) -> str:
    safe = str(ticker).replace("/", "_").replace(os.sep, "_")
    return os.path.join(cache_dir, f"{safe}.json")


def _load(path: str):
    """(found, bars). GENUINE = explicit {"bars": [...]} (bars may be []); a legacy non-empty
    bare list is genuine data; anything else (missing / null / bare [] / unreadable) refetches."""
    if not os.path.exists(path):
        return False, None
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return False, None
    if isinstance(raw, dict) and "bars" in raw:
        return True, list(raw.get("bars") or [])
    if isinstance(raw, list) and raw:
        return True, raw
    return False, None


def _store(path: str, bars) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"bars": list(bars or [])}, f)
    os.replace(tmp, path)


def purge_empty_bars(cache_dir: str = MICROLITE_BARS_CACHE_DIR) -> int:
    """Delete empty/zero-length/unreadable/null/bare-[] bar entries (indistinguishable from
    outage poison) so they refetch. KEEPS genuine {"bars": [...]} (incl. {"bars": []}) and legacy
    non-empty lists. Returns the number purged."""
    if not os.path.isdir(cache_dir):
        return 0
    purged = 0
    for name in sorted(os.listdir(cache_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(cache_dir, name)
        try:
            with open(path) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            os.remove(path)
            purged += 1
            continue
        if raw is None or (isinstance(raw, list) and len(raw) == 0):
            os.remove(path)
            purged += 1
    if purged:
        log.info("[microlite-bars] purged %d empty/poisoned entries from %s", purged, cache_dir)
    return purged


class GuardedBarsCache:
    """Durable per-ticker daily-bars cache with the outage guard + bounded retry + clean-stop.
    `provider.get_bars_asof(ticker, end, lookback)` returns [] on any swallowed error; `session`
    flags whether THIS fetch hit an error (so a genuine empty is cached but an error empty is not)."""

    def __init__(
        self,
        provider,
        session: QuotaTrackingSession,
        end,
        lookback_days: int,
        cache_dir: str = MICROLITE_BARS_CACHE_DIR,
        max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
        retries: int = DEFAULT_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        sleep_fn=time.sleep,
    ) -> None:
        self.provider = provider
        self.session = session
        self.end = end
        self.lookback_days = int(lookback_days)
        self.cache_dir = cache_dir
        self.max_consecutive = int(max_consecutive)
        self.retries = max(1, int(retries))
        self.backoff_base = float(backoff_base)
        self._sleep = sleep_fn
        self.consecutive_failures = 0
        self.errors = 0
        self.fetched = 0

    def fetch(self, ticker: str) -> list:
        """Cached genuine daily bars for a ticker (full history to `end`). Sustained failure ->
        QuotaExhausted; a single (non-sustained) failure returns [] WITHOUT caching (retried)."""
        path = _cache_path(self.cache_dir, ticker)
        found, bars = _load(path)
        if found:
            return bars
        for attempt in range(self.retries):
            self.session.reset_flags()
            result = self.provider.get_bars_asof(ticker, self.end, self.lookback_days)
            if not self.session.error_flag:  # GENUINE (valid 200), incl. a genuine empty
                _store(path, result)
                self.consecutive_failures = 0
                self.fetched += 1
                return list(result or [])
            if attempt < self.retries - 1:
                self._sleep(self.backoff_base * (2**attempt))
        self.errors += 1
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.max_consecutive:
            raise QuotaExhausted(
                f"{self.consecutive_failures} consecutive bars fetch failures (sustained EODHD outage/quota)"
            )
        return []  # leave uncached; retried on a later run

    def count_files(self) -> int:
        if not os.path.isdir(self.cache_dir):
            return 0
        return sum(1 for n in os.listdir(self.cache_dir) if n.endswith(".json"))


def build_guarded_bars(
    end,
    lookback_days: int,
    cache_dir: str = MICROLITE_BARS_CACHE_DIR,
    adjustment: str = "split_only",
    timeout: int = BARS_TIMEOUT_SECONDS,
    max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
) -> GuardedBarsCache:
    """A GuardedBarsCache over a fresh EODHDPriceProvider with a QuotaTrackingSession and a raised
    timeout (network only on a cache miss). split_only adjustment (microstructure convention:
    split-adjusted, dividends excluded). Scoped to a dedicated cache dir."""
    from connectors.eodhd_connector import EODHDPriceProvider

    session = QuotaTrackingSession()
    provider = EODHDPriceProvider(session=session, adjustment=adjustment, timeout=timeout)
    return GuardedBarsCache(
        provider, session, end, lookback_days, cache_dir=cache_dir, max_consecutive=max_consecutive
    )
