"""diag/refprice.py -- reference-price resolver for the fill-slippage measurement.

Resolves, for a fill on a given DATE, that day's OPEN and the immediately prior trading day's CLOSE
from EODHD daily bars. Driven ONLY by the FILL DATE (never a research/study window), and it NEVER
silently returns None: every miss carries an explicit reason (HTTP/transport error, symbol not
found, empty response, or the fill date lying outside the returned bars) plus the actual request
made (symbol as sent + queried, and the date range). Fetches directly (not via the connector's
get_bars_asof, which collapses every failure to [] and hides the reason); raw open/close are exactly
what we compare a same-day fill against. Bars are cached durably with a guard -- only a successful
NON-EMPTY fetch is written; errors and empties are NEVER cached, so a later run retries them.
"""

from __future__ import annotations

import json
import math
import os
from datetime import date, timedelta

import requests

DEFAULT_BASE_URL = "https://eodhd.com/api"
DEFAULT_CACHE_DIR = os.path.join("data", "fill_ref_cache")
DEFAULT_LOOKBACK_DAYS = 8  # a few trading days before the fill date -> covers the prior close


def eodhd_symbol(sym: str) -> str:
    """Alpaca/broker symbol -> EODHD symbol. Bare 'APPF' -> 'APPF.US'; class shares 'BRK.B' ->
    'BRK-B.US' (EODHD's dash convention); an explicit '*.US' passes through unchanged."""
    s = str(sym).strip().upper()
    if s.endswith(".US"):
        return s
    if "." in s:
        return s.replace(".", "-") + ".US"
    return s + ".US"


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def select_references(bars: list, fill_date: str) -> tuple:
    """PURE. (ref_open, prior_close, reason) for `fill_date` from `bars`. Driven ONLY by fill_date:
    the fill-date bar's OPEN and the immediately prior trading day's CLOSE. Reason is 'ok' when the
    open resolves, else it names why (empty bars / date outside the returned range / a data gap)."""
    if not bars:
        return None, None, "no_bars_returned"
    by_date = {}
    for b in bars:
        d = str(b.get("date"))[:10]
        if d and d != "None":
            by_date[d] = b
    prior = sorted(d for d in by_date if d < fill_date)
    prior_close = _num(by_date[prior[-1]].get("close")) if prior else None
    day = by_date.get(fill_date)
    if day is None:
        avail = sorted(by_date)
        if avail and fill_date > avail[-1]:
            reason = "fill_date_after_returned_bars"
        elif avail and fill_date < avail[0]:
            reason = "fill_date_before_returned_bars"
        else:
            reason = "no_bar_for_fill_date"  # gap / non-trading day inside the range
        return None, prior_close, reason
    return _num(day.get("open")), prior_close, "ok"


def classify_failure(status, body) -> str:
    """PURE. Name a non-usable HTTP response: transport error (no status), 404/other HTTP error,
    or a not-found body."""
    if status is None:
        return "transport_error"
    if status == 404:
        return "symbol_not_found_http_404"
    if int(status) >= 400:
        return f"http_error_{int(status)}"
    if body and "not found" in str(body).lower():
        return "symbol_not_found"
    return "empty_response"  # 200 but no usable list


class ReferenceResolver:
    """Resolve (open, prior_close, reason, request) per (symbol, fill_date). `fetch` is injectable
    (url -> (status, body, parsed_json)) so tests run network-free; the default hits EODHD EOD."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        session=None,
        timeout: int = 15,
        cache_dir: str | None = DEFAULT_CACHE_DIR,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        fetch=None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("EODHD_API_KEY", "")
        self.base_url = base_url
        self.session = session or requests.Session()
        self.timeout = timeout
        self.cache_dir = cache_dir
        self.lookback_days = int(lookback_days)
        self._fetch = fetch or self._http_fetch

    def _range(self, fill_date: str) -> tuple:
        """A small range bracketing the FILL DATE (a few trading days back, weekend/holiday buffer)."""
        end = date.fromisoformat(fill_date)
        start = end - timedelta(days=int(self.lookback_days * 1.6) + 4)
        return start.isoformat(), end.isoformat()

    def _http_fetch(self, url: str) -> tuple:
        try:
            r = self.session.get(url, timeout=self.timeout)
            try:
                js = r.json()
            except ValueError:
                js = None
            return r.status_code, r.text[:300], js
        except requests.exceptions.RequestException as e:
            return None, str(e)[:300], None

    def _cache_path(self, sym_q: str, frm: str, to: str):
        if not self.cache_dir:
            return None
        os.makedirs(self.cache_dir, exist_ok=True)
        return os.path.join(self.cache_dir, f"{sym_q}_{frm}_{to}.json")

    def resolve(self, symbol: str, fill_date: str | None) -> dict:
        if not fill_date:
            return {"ref_open": None, "ref_prior_close": None, "reference_reason": "unresolved_fill_date",
                    "reference_request": {"symbol": symbol, "symbol_queried": None, "from": None, "to": None}}
        sym_q = eodhd_symbol(symbol)
        frm, to = self._range(fill_date)
        request = {"symbol": str(symbol), "symbol_queried": sym_q, "from": frm, "to": to}

        bars = self._cache_read(sym_q, frm, to)
        if bars is None:
            if not self.api_key:
                return {"ref_open": None, "ref_prior_close": None, "reference_reason": "eodhd_api_key_not_set",
                        "reference_request": request}
            url = f"{self.base_url}/eod/{sym_q}?from={frm}&to={to}&api_token={self.api_key}&fmt=json&order=a"
            status, body, js = self._fetch(url)
            if isinstance(js, list) and js:
                bars = js
                self._cache_write(sym_q, frm, to, bars, request)  # SUCCESS only -> durable
            else:
                reason = "empty_response" if isinstance(js, list) else classify_failure(status, body)
                return {"ref_open": None, "ref_prior_close": None, "reference_reason": reason,
                        "reference_request": request}  # errors/empties NOT cached

        ref_open, prior_close, reason = select_references(bars, fill_date)
        return {"ref_open": ref_open, "ref_prior_close": prior_close,
                "reference_reason": reason, "reference_request": request}

    def _cache_read(self, sym_q, frm, to):
        cp = self._cache_path(sym_q, frm, to)
        if not cp or not os.path.exists(cp):
            return None
        try:
            with open(cp) as f:
                bars = json.load(f).get("bars")
            return bars if isinstance(bars, list) and bars else None
        except (OSError, ValueError):
            return None

    def _cache_write(self, sym_q, frm, to, bars, request) -> None:
        cp = self._cache_path(sym_q, frm, to)
        if not cp:
            return
        try:
            with open(cp, "w") as f:
                json.dump({"bars": bars, "request": request}, f)
        except OSError:
            pass
