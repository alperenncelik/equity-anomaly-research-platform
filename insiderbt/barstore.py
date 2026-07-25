"""insiderbt/barstore.py -- ONE full-history bar fetch per name, sliced in memory.

WHY THIS EXISTS. backtest.cache.DiskCachedPriceProvider keys as-of queries per
(ticker, end_date, lookback) -- one file and one upstream call each. The event engine marks every
open position every day, so a 60-day hold over ~10k events would issue on the order of a MILLION
as-of calls. That is not a quota this study can spend, and it is not what the design expects
("roughly one full-history EOD call per event name + SPY").

BarStore fetches each name's whole history ONCE (a single cache key, so a rerun is free) and then
answers as-of / on-date / trailing-ADV queries from memory. It deliberately exposes
`get_bars_asof` with the provider signature, so the engine, the walk-forward and the CAR builder
consume it unchanged and stay testable against a synthetic provider.

Not fabricated: a name whose history the provider does not serve stays EMPTY, and every query for
it returns None. Nothing is interpolated or carried across names.
"""

from __future__ import annotations

import statistics
from datetime import date

FULL_HISTORY_LOOKBACK = 3400  # calendar days back from the window end (~13 years; covers 2013+)


class BarStore:
    """In-memory per-ticker bar series built from one upstream full-history call each."""

    def __init__(self, provider, end_date, lookback_days: int = FULL_HISTORY_LOOKBACK) -> None:
        self.provider = provider
        self.end_date = end_date if isinstance(end_date, date) \
            else date.fromisoformat(str(end_date)[:10])
        self.lookback_days = int(lookback_days)
        self._dates: dict[str, list[str]] = {}
        self._bars: dict[str, dict[str, dict]] = {}
        self.fetches = 0
        self.empty_names: set = set()

    # -- loading --------------------------------------------------------------
    def load(self, ticker: str) -> bool:
        """Fetch and index one name's full history. Returns True if any bars are held.
        Raises whatever the provider raises (the QuotaGuard layer above it owns quota policy)."""
        if ticker in self._dates:
            return bool(self._dates[ticker])
        self.fetches += 1
        bars = self.provider.get_bars_asof(ticker, self.end_date, self.lookback_days) or []
        idx: dict[str, dict] = {}
        for b in bars:
            d = str(b.get("date"))[:10]
            if len(d) == 10:
                idx[d] = b
        self._bars[ticker] = idx
        self._dates[ticker] = sorted(idx)
        if not idx:
            self.empty_names.add(ticker)
        return bool(idx)

    def raw_bars(self, ticker: str) -> list[dict]:
        """Ascending bars as fetched -- used by the frozen price-validation pass."""
        self.load(ticker)
        return [self._bars[ticker][d] for d in self._dates[ticker]]

    # -- provider-shaped API (drop-in for the engine / CAR) --------------------
    def get_bars_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[dict]:
        """The last `lookback_days` held bars on/before `end_date`, ascending -- from memory."""
        self.load(ticker)
        ds = self._dates.get(ticker) or []
        if not ds:
            return []
        cut = str(end_date)[:10]
        import bisect
        hi = bisect.bisect_right(ds, cut)
        if hi <= 0:
            return []
        lo = max(0, hi - int(lookback_days))
        return [self._bars[ticker][d] for d in ds[lo:hi]]

    # -- convenience ----------------------------------------------------------
    def adv_dollars_asof(self, ticker: str, d, window_days: int) -> float | None:
        """Trailing median dollar volume over the last `window_days` bars on/before `d`.

        Matches peadmc exactly: median of close*volume over the trailing window, None when the
        window holds no usable bar (the caller then SKIPS the name -- never a guessed ADV)."""
        bars = self.get_bars_asof(ticker, d, window_days)
        dv = [float(b["close"]) * float(b["volume"]) for b in bars
              if b.get("close") and b.get("volume")]
        return statistics.median(dv) if dv else None

    def stats(self) -> dict:
        return {
            "full_history_fetches": self.fetches,
            "names_held": sum(1 for t in self._dates if self._dates[t]),
            "names_empty": len(self.empty_names),
            "lookback_days": self.lookback_days,
            "note": ("one upstream full-history call per name (plus SPY); all as-of / on-date / "
                     "trailing-ADV queries are served from memory"),
        }
