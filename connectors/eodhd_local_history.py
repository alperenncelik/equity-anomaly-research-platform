"""connectors/eodhd_local_history.py -- OFFLINE fetch-cost optimizer for EODHD
split_only backtests. ADDITIVE, dev-only; the live path never imports this.

WHY: peadbt marks each open position every day via get_closes_asof(ticker, day, 5),
so a multi-year short book needs ~1e6 distinct point-in-time price pulls -- each a
2-call EODHD hit (EOD + /splits). LocalEODHDProvider collapses that to ONE full-
history fetch per ticker (EOD + /splits over the whole span), cached to disk, and
serves every (ticker, as-of, lookback) slice LOCALLY.

CORRECTNESS (the whole point): it SUBCLASSES EODHDPriceProvider and overrides ONLY
the HTTP layer (_get_json). get_bars_asof / get_closes_asof -- including the
point-in-time split_factor math bounded by to=end -- run UNCHANGED, just fed from the
cached full payload filtered to the requested [from, to] window. So a warmed slice is
byte-identical to a live per-day fetch (verified in tests + a live-sample check). No
look-ahead is introduced: the same to=end split bounding is preserved because the
override honors the URL's from/to. Native floats / JSON-safe. No fabrication: a symbol
whose full fetch fails serves [] (logged), exactly like the parent.
"""

from __future__ import annotations

import bisect
import json
import logging
import os
from urllib.parse import parse_qs, urlparse

from connectors.eodhd_connector import PRICE_ADJ_SPLIT_ONLY, EODHDPriceProvider

log = logging.getLogger(__name__)

DEFAULT_RAW_DIR = "data/eodhd_raw_history"
# Wide enough to cover any lookback before the earliest as-of date and any as-of
# through the secondary window end. EODHD returns only what exists; extra is free.
HIST_START = "2010-01-01"
HIST_END = "2026-06-30"


def _parse_from_to(url: str) -> tuple[str, str]:
    q = parse_qs(urlparse(url).query)
    return (q.get("from", ["0000-00-00"])[0], q.get("to", ["9999-99-99"])[0])


class LocalEODHDProvider(EODHDPriceProvider):
    """EODHDPriceProvider that serves EOD + /splits from a one-per-ticker full-history
    cache instead of per-request HTTP. Adjustment math is the parent's, unchanged."""

    def __init__(
        self,
        *,
        raw_dir: str = DEFAULT_RAW_DIR,
        hist_start: str = HIST_START,
        hist_end: str = HIST_END,
        adjustment: str = PRICE_ADJ_SPLIT_ONLY,
        **kw,
    ) -> None:
        super().__init__(adjustment=adjustment, **kw)
        self.raw_dir = raw_dir
        self.hist_start = hist_start
        self.hist_end = hist_end
        self.net_fetches = 0  # count of full-history network fetches (2 calls each)
        # per-sym in-memory index: {"eod_dates":[...sorted], "eod_rows":[...],
        #                           "sp_dates":[...sorted], "sp_rows":[...]}
        self._idx: dict[str, dict] = {}

    # -- full-history acquisition (disk cache -> network once) -----------------
    def _raw_path(self, sym: str) -> str:
        safe = str(sym).replace("/", "_").replace(os.sep, "_")
        return os.path.join(self.raw_dir, f"{safe}.json")

    def _fetch_full(self, sym: str) -> dict:
        """Full EOD + splits payload for sym over [hist_start, hist_end]. One network
        fetch of each (2 calls) via the PARENT _get_json (real HTTP), then cached."""
        eod_url = (
            f"{self.base_url}/eod/{sym}?from={self.hist_start}&to={self.hist_end}"
            f"&api_token={self.api_key}&fmt=json&order=a"
        )
        sp_url = (
            f"{self.base_url}/splits/{sym}?from={self.hist_start}&to={self.hist_end}"
            f"&api_token={self.api_key}&fmt=json"
        )
        eod = EODHDPriceProvider._get_json(self, eod_url, sym, "EOD")
        sp = EODHDPriceProvider._get_json(self, sp_url, sym, "splits")
        self.net_fetches += 1
        return {
            "eod": eod if isinstance(eod, list) else [],
            "splits": sp if isinstance(sp, list) else [],
        }

    def _ensure(self, sym: str) -> None:
        if sym in self._idx:
            return
        path = self._raw_path(sym)
        payload = None
        if os.path.exists(path):
            try:
                with open(path) as fh:
                    payload = json.load(fh)
            except (OSError, ValueError):
                payload = None
        if payload is None:
            payload = self._fetch_full(sym)
            os.makedirs(self.raw_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(payload, fh)
            os.replace(tmp, path)
        eod_rows = sorted(payload.get("eod", []), key=lambda r: str(r.get("date", "")))
        sp_rows = sorted(payload.get("splits", []), key=lambda r: str(r.get("date", "")))
        self._idx[sym] = {
            "eod_dates": [str(r.get("date", "")) for r in eod_rows],
            "eod_rows": eod_rows,
            "sp_dates": [str(r.get("date", "")) for r in sp_rows],
            "sp_rows": sp_rows,
        }

    # -- HTTP override: serve the requested [from,to] slice from the full cache --
    def _get_json(self, url: str, sym: str, what: str):
        self._ensure(sym)
        frm, to = _parse_from_to(url)
        ix = self._idx.get(sym)
        if ix is None:
            return [] if what in ("EOD", "splits") else None
        if what == "EOD":
            dates, rows = ix["eod_dates"], ix["eod_rows"]
        elif what == "splits":
            dates, rows = ix["sp_dates"], ix["sp_rows"]
        else:
            return None
        lo = bisect.bisect_left(dates, frm)
        hi = bisect.bisect_right(dates, to)
        return rows[lo:hi]
