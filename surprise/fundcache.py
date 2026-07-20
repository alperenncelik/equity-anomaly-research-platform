"""surprise/fundcache.py -- durable, outage-guarded fundamentals cache for the surprise runner.

The surprise study needs per-name quarterly fundamentals (gross_profit history for SUGP) across
a MULTI-DAY run. EODHD's get_fundamentals_history SWALLOWS read/connect timeouts, connection
errors and non-200s and returns [] -- so an OUTAGE is indistinguishable from a genuine 200-empty
at the caller, and a naive cache persists the outage empty, PERMANENTLY dropping every affected
name (an alphabetical swath of BP*/BR*... was hit that way). This mirrors the price path guard
(surprise/pricecache.py):

  * a fetch whose session flagged an error (timeout/connection/non-200) is NEVER cached -- the
    name is left uncached so a later run retries it;
  * only GENUINE data is cached, and a genuine 200-empty is cached EXPLICITLY as {"rows": []}
    (distinct from a bare-empty legacy/poison entry, so the purge and the guard can tell them
    apart);
  * a bounded retry with backoff (default 3 attempts, exponential) at a raised timeout absorbs
    transient blips; on N consecutive sustained failures it raises QuotaExhausted so the runner
    stops CLEANLY with a progress report instead of grinding the whole universe into poison.

Additive, scoped to this runner; qualfactor/, peadmc/, ledger and params untouched.
"""

from __future__ import annotations

import json
import logging
import os
import time

from surprise.pricecache import QuotaExhausted, QuotaTrackingSession

log = logging.getLogger(__name__)

SURPRISE_FUND_CACHE_DIR = "data/surprise_fundamentals_cache"
FUND_TIMEOUT_SECONDS = 30  # raised vs the 15s default, for a flaky connection
DEFAULT_MAX_CONSECUTIVE_FAILURES = 20
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_BASE = 1.0  # seconds; attempt k waits backoff_base * 2**k


def _cache_path(cache_dir: str, ticker: str) -> str:
    safe = str(ticker).replace("/", "_").replace(os.sep, "_")
    return os.path.join(cache_dir, f"{safe}.json")


def _load(path: str):
    """(found, rows). A GENUINE entry is the explicit dict {"rows": [...]} (rows may be []);
    a legacy NON-empty bare list is treated as genuine data; anything else (missing, unreadable,
    null, bare []) is 'not cached' so it refetches (and is deleted by the purge)."""
    if not os.path.exists(path):
        return False, None
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return False, None
    if isinstance(raw, dict) and "rows" in raw:
        return True, list(raw.get("rows") or [])  # explicit genuine (incl. genuine empty)
    if isinstance(raw, list) and raw:
        return True, raw  # legacy non-empty -> genuine data
    return False, None  # legacy null / bare [] / other -> refetch


def _store(path: str, rows) -> None:
    """Store a GENUINE result explicitly, atomically. A genuine empty is {"rows": []} (NOT a
    bare [] / null), so it is distinguishable from outage poison."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"rows": list(rows or [])}, f)
    os.replace(tmp, path)


def purge_empty_entries(cache_dir: str = SURPRISE_FUND_CACHE_DIR) -> int:
    """Delete empty/zero-length fundamentals cache entries (unreadable, null, or a bare [] --
    indistinguishable from outage-poisoned ones) so the next run refetches them. KEEPS genuine
    entries: the explicit {"rows": [...]} (incl. a genuine {"rows": []}) and legacy non-empty
    lists. Returns the number purged."""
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
            os.remove(path)  # unreadable / zero-length -> poison
            purged += 1
            continue
        is_legacy_empty = raw is None or (isinstance(raw, list) and len(raw) == 0)
        if is_legacy_empty:  # bare null / [] -> indistinguishable poison
            os.remove(path)
            purged += 1
    if purged:
        log.info("[fundcache] purged %d empty/poisoned entries from %s", purged, cache_dir)
    return purged


class GuardedFundamentalsCache:
    """Durable per-ticker fundamentals cache with the outage guard + bounded retry + clean-stop.
    `client.get_fundamentals_history(ticker)` returns [] on any swallowed error; `session` flags
    whether THIS fetch hit an error (so a genuine empty is cached but an error empty is not)."""

    def __init__(
        self,
        client,
        session: QuotaTrackingSession,
        cache_dir: str = SURPRISE_FUND_CACHE_DIR,
        max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
        retries: int = DEFAULT_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        sleep_fn=time.sleep,
    ) -> None:
        self.client = client
        self.session = session
        self.cache_dir = cache_dir
        self.max_consecutive = int(max_consecutive)
        self.retries = max(1, int(retries))
        self.backoff_base = float(backoff_base)
        self._sleep = sleep_fn
        self.consecutive_failures = 0
        self.errors = 0
        self.fetched = 0

    def fetch(self, ticker: str) -> list:
        """Cached genuine rows for a ticker. On sustained failure raises QuotaExhausted; on a
        single (non-sustained) failure returns [] WITHOUT caching (retried next run)."""
        path = _cache_path(self.cache_dir, ticker)
        found, rows = _load(path)
        if found:
            return rows
        for attempt in range(self.retries):
            self.session.reset_flags()
            result = self.client.get_fundamentals_history(ticker)
            if not self.session.error_flag:  # GENUINE (valid 200), incl. a genuine empty
                _store(path, result)
                self.consecutive_failures = 0
                self.fetched += 1
                return list(result or [])
            if attempt < self.retries - 1:  # transient? back off and retry the SAME name
                self._sleep(self.backoff_base * (2**attempt))
        # all attempts failed -> outage for this name: DO NOT cache; count it.
        self.errors += 1
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.max_consecutive:
            raise QuotaExhausted(
                f"{self.consecutive_failures} consecutive fundamentals fetch failures "
                "(sustained EODHD outage)"
            )
        return []  # leave uncached; the name retries on a later run

    def count_files(self) -> int:
        if not os.path.isdir(self.cache_dir):
            return 0
        return sum(1 for n in os.listdir(self.cache_dir) if n.endswith(".json"))


def build_fundamentals_panel(names, cache: GuardedFundamentalsCache, lag_days=None):
    """Assemble a FundamentalsPanel over `names` via the guarded cache. Unlike
    fundpanel.build_panel (which catches EVERY exception -> []), this PROPAGATES QuotaExhausted
    so the runner can stop cleanly on a sustained outage. A single failed name degrades to [] for
    this run (uncached -> retried next run)."""
    from fundpanel.panel import FundamentalsPanel

    rows_by_ticker: dict[str, list] = {}
    for t in names:
        rows_by_ticker[t] = cache.fetch(t) or []
    return FundamentalsPanel(rows_by_ticker, lag_days=lag_days)


def build_guarded_fundamentals(
    cache_dir: str = SURPRISE_FUND_CACHE_DIR,
    timeout: int = FUND_TIMEOUT_SECONDS,
    max_consecutive: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
) -> GuardedFundamentalsCache:
    """A GuardedFundamentalsCache backed by a fresh EODHDClient with a QuotaTrackingSession and a
    raised timeout (network only on a cache miss). Scoped to THIS runner's dedicated cache dir."""
    from connectors.eodhd_connector import EODHDClient

    session = QuotaTrackingSession()
    client = EODHDClient(session=session, timeout=timeout)
    return GuardedFundamentalsCache(client, session, cache_dir=cache_dir, max_consecutive=max_consecutive)
