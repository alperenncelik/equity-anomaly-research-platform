"""
connectors/eodhd_connector.py

EODHD REST clients — earnings calendar (EODHDClient) and, since the EOD price
entitlement was purchased (verified 2026-07-02, see
results/eodhd_capability_probe.json), EOD prices (EODHDPriceProvider).

Holds the HTTP + normalization logic that previously lived inside
strategies/pead_strategy.py. Strategies now go through
connectors.market_data.MarketDataService instead of talking to EODHD directly.

EODHDPriceProvider is ADDITIVE and backtest-facing: it is selected as the
OFFLINE backtest price source only via BACKTEST_PRICE_SOURCE=eodhd
(config/settings.py); the default source stays Polygon and the live
get_closes()/news path is Polygon regardless.
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://eodhd.com/api"


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _safe_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _clean_iso_date(value) -> str | None:
    """Return a valid ISO date string (YYYY-MM-DD) or None.

    EODHD sometimes emits an empty string or a '0000-00-00' placeholder for an
    unknown filing date; those are treated as MISSING (None), never fabricated
    into a real date. Only the date portion is kept."""
    if not value:
        return None
    s = str(value)[:10]
    try:
        date.fromisoformat(s)
    except ValueError:
        return None
    return s


def _parse_split_ratio(value) -> float | None:
    """EODHD encodes a split as 'new/old' (e.g. '4.000000/1.000000' = 4:1
    forward). Return new/old as a float, or None if unparseable/degenerate."""
    try:
        num_s, den_s = str(value).split("/")
        num, den = float(num_s), float(den_s)
    except (TypeError, ValueError, AttributeError):
        return None
    if den == 0.0 or not (num > 0.0):
        return None
    return num / den


# Valid backtest price-adjustment modes (see EODHDPriceProvider).
PRICE_ADJ_SPLIT_ONLY = "split_only"
PRICE_ADJ_TOTAL_RETURN = "total_return"
PRICE_ADJUSTMENTS = (PRICE_ADJ_SPLIT_ONLY, PRICE_ADJ_TOTAL_RETURN)


# ADDITIVE CbOP (cash-based operating profitability) quarterly line items -- the
# operating-profitability inputs (SG&A, R&D) plus the working-capital-accrual flow items
# whose YoY change the CbOP signal needs. EODHD's Yahoo-normalized Financials use these
# standardized keys; candidates are tried in priority order and ONLY a key actually
# present with a numeric value is read (absent -> None, NEVER fabricated). The coverage
# preflight (scripts/cashprof_coverage_preflight.py) reports real per-field availability
# and the raw keys actually seen over the live universe -- these candidate names are
# "confirm against live EODHD".
#
# CAVEAT: several working-capital items (prepaid expenses, accrued expenses, current
# deferred revenue) are frequently ABSENT from EODHD's normalized schema (folded into
# otherCurrentLiab). Per Ball, Gerakos, Linnainmaa & Nikolaev (2016) the CHANGE of an
# absent component is zero-filled downstream and COUNTED in the coverage diagnostic --
# so thin coverage here is itself the finding, not an error.
_CBOP_INCOME_FIELDS: dict[str, tuple[str, ...]] = {
    "sga": ("sellingGeneralAdministrative",),
    "research_development": ("researchDevelopment",),
}
_CBOP_BALANCE_FIELDS: dict[str, tuple[str, ...]] = {
    "net_receivables": ("netReceivables",),
    "inventory": ("inventory",),
    "prepaid_expenses": ("prepaidExpenses",),
    "accounts_payable": ("accountsPayable",),
    "deferred_revenue_current": ("deferredRevenue",),
    "deferred_revenue_long_term": ("deferredLongTermLiab",),
    "accrued_expenses": ("accruedExpenses", "accountsPayableAndAccruedExpense"),
}


def _first_present(d: dict, candidates: tuple[str, ...]) -> float | None:
    """First candidate key present in `d` with a numeric (safe-float) value, else None.
    A present-but-null or non-numeric key falls through to the next candidate; an absent
    line item returns None (recorded missing, never fabricated)."""
    for k in candidates:
        if k in d:
            v = _safe_float(d.get(k))
            if v is not None:
                return v
    return None


class EODHDClient:
    """Low-level EODHD REST client. Dependency-injectable; reads EODHD_API_KEY
    from the environment unless an explicit key is provided."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 15,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("EODHD_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout

    def get_earnings_calendar(self, lookback_days: int) -> list[dict]:
        """
        Fetch earnings reports from the EODHD earnings calendar endpoint.

        Returns a normalized list of dicts with keys:
            ticker, actual_eps, consensus_eps, report_date, transcript_snippet
        (US equities only; the ".US" suffix is stripped). Returns [] on any error.
        """
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set — returning no earnings")
            return []

        from_date = (date.today() - timedelta(days=lookback_days)).isoformat()
        to_date = date.today().isoformat()
        url = (
            f"{self.base_url}/calendar/earnings"
            f"?from={from_date}&to={to_date}"
            f"&api_token={self.api_key}&fmt=json"
        )

        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            raw = resp.json().get("earnings", [])
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd] earnings fetch HTTP %s: %s", status, body)
            return []
        except requests.exceptions.RequestException as e:
            log.error("[eodhd] earnings request failed: %s", e)
            return []
        except ValueError as e:
            # JSON decode error — EODHD occasionally returns non-JSON on errors
            log.error("[eodhd] returned non-JSON response: %s", e)
            return []

        earnings: list[dict] = []
        for row in raw:
            code = row.get("code", "")
            # EODHD returns codes like "AAPL.US" — keep only US equities, strip suffix
            if not code.endswith(".US"):
                continue
            earnings.append(
                {
                    "ticker": code.replace(".US", ""),
                    "actual_eps": _safe_float(row.get("actual")),
                    "consensus_eps": _safe_float(row.get("estimate")),
                    # Revenue actual/estimate are present on some feeds/plans; default
                    # to None so PEAD's revenue-surprise term is skipped when absent.
                    "revenue_actual": _safe_float(row.get("revenue_actual")),
                    "revenue_estimate": _safe_float(row.get("revenue_estimate")),
                    "report_date": row.get("report_date", to_date),
                    "transcript_snippet": "",  # filled by a separate transcript fetch if available
                }
            )

        log.info("[eodhd] returned %d US earnings rows", len(earnings))
        return earnings

    def get_earnings_history(self, symbol: str, from_date: str, to_date: str) -> list[dict]:
        """HISTORICAL earnings for a SINGLE symbol over [from_date, to_date] via the
        EODHD calendar/earnings endpoint's `symbols` filter.

        Additive OFFLINE-audit helper (scripts/audit_pead_feasibility.py); the LIVE
        PEAD path still uses get_earnings_calendar(). Same EPS normalization, PLUS
        the fields a point-in-time audit needs: the announcement `report_date`, the
        fiscal-period `period_date`, and the before/after-market `timing`. Revenue
        actual/estimate are passed through when the plan/feed provides them (None
        otherwise — the $59.99 calendar feed is EPS-only). Returns [] on any error.
        """
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set — returning no earnings history")
            return []

        sym = symbol if "." in symbol else f"{symbol}.US"
        url = (
            f"{self.base_url}/calendar/earnings"
            f"?from={from_date}&to={to_date}"
            f"&symbols={sym}&api_token={self.api_key}&fmt=json"
        )
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            raw = resp.json().get("earnings", [])
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd] earnings-history HTTP %s for %s: %s", status, sym, body)
            return []
        except requests.exceptions.RequestException as e:
            log.error("[eodhd] earnings-history request failed for %s: %s", sym, e)
            return []
        except ValueError as e:
            log.error("[eodhd] earnings-history non-JSON for %s: %s", sym, e)
            return []

        out: list[dict] = []
        for row in raw:
            code = str(row.get("code", ""))
            out.append(
                {
                    "ticker": code.replace(".US", ""),
                    "report_date": row.get("report_date"),  # announcement date
                    "period_date": row.get("date"),  # fiscal-period end
                    "timing": row.get("before_after_market"),  # BeforeMarket/AfterMarket/None
                    "actual_eps": _safe_float(row.get("actual")),
                    "consensus_eps": _safe_float(row.get("estimate")),
                    "revenue_actual": _safe_float(row.get("revenue_actual")),
                    "revenue_estimate": _safe_float(row.get("revenue_estimate")),
                }
            )
        log.info(
            "[eodhd] %s: %d historical earnings rows %s..%s", sym, len(out), from_date, to_date
        )
        return out

    def get_fundamentals(self, ticker: str) -> dict:
        """
        Fetch a small normalized slice of EODHD fundamentals for a ticker:
            {market_cap, profit_margin, pe_ratio, sector}
        Used by PEAD's fundamental filters and by risk sector classification.
        `sector` prefers the GICS sector (General::GicSector), falling back to
        EODHD's General::Sector, else None. Returns {} on any error or missing
        data (e.g. the endpoint is not in the current plan), so callers degrade
        gracefully rather than failing.
        """
        if not self.api_key:
            return {}

        url = f"{self.base_url}/fundamentals/{ticker}.US?api_token={self.api_key}&fmt=json"
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json() or {}
        except requests.exceptions.RequestException as e:
            log.debug("[eodhd] fundamentals fetch failed for %s: %s", ticker, e)
            return {}
        except ValueError as e:
            log.debug("[eodhd] fundamentals non-JSON for %s: %s", ticker, e)
            return {}

        highlights = payload.get("Highlights", {}) or {}
        general = payload.get("General", {}) or {}
        sector = general.get("GicSector") or general.get("Sector") or None

        return {
            "market_cap": _safe_float(highlights.get("MarketCapitalization")),
            "profit_margin": _safe_float(highlights.get("ProfitMargin")),
            "pe_ratio": _safe_float(highlights.get("PERatio")),
            "sector": str(sector) if sector else None,
        }

    def get_fundamentals_history(self, ticker: str) -> list[dict]:
        """HISTORICAL quarterly fundamentals for a SINGLE symbol (OFFLINE-only —
        for the PIT fundamentals panel; the live path uses get_fundamentals()).

        Pulls /fundamentals/{ticker}.US and joins the quarterly Income_Statement
        and Balance_Sheet by fiscal period-end, returning one native-float row per
        quarter (ascending by period_end_date):

            {period_end_date, filing_date, filing_date_missing,
             total_revenue, cost_of_revenue, gross_profit, total_assets,
             shares_outstanding,
             # ADDITIVE CbOP inputs (SG&A, R&D + working-capital flow items); each is a
             # native float or None when EODHD omits the line item (never fabricated):
             sga, research_development, net_receivables, inventory, prepaid_expenses,
             accounts_payable, deferred_revenue_current, deferred_revenue_long_term,
             accrued_expenses}

        `filing_date` is the POINT-IN-TIME anchor (the date the quarter was first
        knowable), preferred from the income statement and falling back to the
        balance sheet. When EODHD omits it (or gives a '0000-00-00' placeholder),
        `filing_date` is None and `filing_date_missing` is True — this method
        NEVER fabricates it; the panel layer applies a LABELLED period_end+lag
        proxy instead. Each line item is a native float or None (never invented).

        Graceful-degrade to [] on HTTP error, non-JSON, or when the quarterly
        Financials sections are absent (e.g. the endpoint is not in the plan).
        """
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set — returning no fundamentals history")
            return []

        sym = ticker if "." in ticker else f"{ticker}.US"
        url = f"{self.base_url}/fundamentals/{sym}?api_token={self.api_key}&fmt=json"
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json() or {}
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd] fundamentals-history HTTP %s for %s: %s", status, sym, body)
            return []
        except requests.exceptions.RequestException as e:
            log.error("[eodhd] fundamentals-history request failed for %s: %s", sym, e)
            return []
        except ValueError as e:
            log.error("[eodhd] fundamentals-history non-JSON for %s: %s", sym, e)
            return []

        financials = payload.get("Financials") or {}
        inc_q = (financials.get("Income_Statement") or {}).get("quarterly") or {}
        bal_q = (financials.get("Balance_Sheet") or {}).get("quarterly") or {}
        if not inc_q and not bal_q:
            log.info("[eodhd] %s: no quarterly Financials sections (plan/coverage)", sym)
            return []

        out: list[dict] = []
        for key in sorted(set(inc_q) | set(bal_q)):
            inc = inc_q.get(key) or {}
            bal = bal_q.get(key) or {}
            period_end = _clean_iso_date(inc.get("date") or bal.get("date") or key)
            if period_end is None:
                log.debug("[eodhd] %s: skipping quarter with invalid period end %r", sym, key)
                continue
            filing_date = _clean_iso_date(inc.get("filing_date") or bal.get("filing_date"))
            row = {
                "period_end_date": period_end,
                "filing_date": filing_date,
                "filing_date_missing": filing_date is None,
                "total_revenue": _safe_float(inc.get("totalRevenue")),
                "cost_of_revenue": _safe_float(inc.get("costOfRevenue")),
                "gross_profit": _safe_float(inc.get("grossProfit")),
                "total_assets": _safe_float(bal.get("totalAssets")),
                "shares_outstanding": _safe_float(bal.get("commonStockSharesOutstanding")),
            }
            # ADDITIVE CbOP inputs (absent line item -> None, never fabricated).
            for field, candidates in _CBOP_INCOME_FIELDS.items():
                row[field] = _first_present(inc, candidates)
            for field, candidates in _CBOP_BALANCE_FIELDS.items():
                row[field] = _first_present(bal, candidates)
            out.append(row)

        out.sort(key=lambda r: r["period_end_date"])
        n_proxy = sum(1 for r in out if r["filing_date_missing"])
        log.info(
            "[eodhd] %s: %d quarterly fundamentals rows (%d missing filing_date)",
            sym,
            len(out),
            n_proxy,
        )
        return out

    def get_fundamentals_raw(self, ticker: str) -> dict:
        """The FULL raw /fundamentals payload for a ticker (OFFLINE-only -- used by the
        CbOP coverage preflight to enumerate the ACTUAL Income_Statement / Balance_Sheet
        quarterly keys EODHD returns, so the candidate-key mapping can be confirmed
        against live data). Returns {} on any error or when the API key is unset
        (graceful-degrade, never fabricated)."""
        if not self.api_key:
            log.warning("[eodhd] EODHD_API_KEY not set -- returning empty raw fundamentals")
            return {}
        sym = ticker if "." in ticker else f"{ticker}.US"
        url = f"{self.base_url}/fundamentals/{sym}?api_token={self.api_key}&fmt=json"
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json() or {}
        except (requests.exceptions.RequestException, ValueError) as e:
            log.error("[eodhd] raw fundamentals fetch failed for %s: %s", sym, e)
            return {}


class EODHDPriceProvider:
    """EODHD EOD daily-price provider with an explicit ADJUSTMENT MODE.

    Two modes (fixed by config; default split_only for backtests):
      * "split_only"    -- back-adjust the RAW `close` by split ratios ONLY
        (EODHD /splits endpoint); dividends are NOT removed. This matches
        Polygon's `adjusted=true` convention, so the two sources are
        comparable and prior split-only results stay the reference.
      * "total_return"  -- use EODHD's `adjusted_close` directly (splits AND
        dividends, i.e. total return).
    The active mode's value is exposed per-bar as `adj_close` and is what
    get_closes_asof returns; the RAW `close`/`adjusted_close`/`volume` are
    always kept in the bar so volume stays in the cached payload and the two
    conventions are both inspectable.

    `price_asof_tag` = "eodhd_<mode>" -- callers namespace caches by it so the
    two modes can NEVER share a cache entry (see MarketDataService /
    backtest.cache).

    Conforms to the PriceProvider shape used by the OFFLINE backtest path
    (get_closes_asof / get_closes / get_bars_asof); news is NOT served here
    (returns [], logged) -- the live news path stays Polygon.

    Requires the EOD entitlement (verified by scripts/diagnose_eodhd_eod.py;
    depth >= 1995, delisted names covered). No fabrication: HTTP errors,
    non-JSON bodies and empty windows return [] and are logged, never guessed.
    Back-adjustment caveat (both modes, same as Polygon): adjustments apply
    corporate actions that occurred AFTER the as-of date (documented
    limitation); the splits fetch is bounded by to=end so it is point-in-time.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 15,
        adjustment: str = PRICE_ADJ_SPLIT_ONLY,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("EODHD_API_KEY", "")
        self.base_url = base_url
        self._session = session or requests.Session()
        self.timeout = timeout
        adj = str(adjustment).lower()
        if adj not in PRICE_ADJUSTMENTS:
            log.warning(
                "[eodhd-prices] unknown adjustment %r -- using %s",
                adjustment,
                PRICE_ADJ_SPLIT_ONLY,
            )
            adj = PRICE_ADJ_SPLIT_ONLY
        self.adjustment = adj

    @property
    def price_asof_tag(self) -> str:
        """Cache-namespace token: modes must never share a cache entry."""
        return f"eodhd_{self.adjustment}"

    # -- window helper ---------------------------------------------------------
    @staticmethod
    def _window(end_date, lookback_days: int) -> tuple[date, date]:
        end = _as_date(end_date)
        start = end - timedelta(days=int(lookback_days * 1.6) + 5)  # weekend/holiday buffer
        return start, end

    def _get_json(self, url: str, sym: str, what: str):
        """GET -> parsed JSON, or None on any error (logged, never guessed)."""
        try:
            resp = self._session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", "?")
            body = e.response.text[:200] if e.response is not None else ""
            log.error("[eodhd-prices] %s HTTP %s for %s: %s", what, status, sym, body)
        except requests.exceptions.RequestException as e:
            log.error("[eodhd-prices] %s request failed for %s: %s", what, sym, e)
        except ValueError as e:
            log.error("[eodhd-prices] %s non-JSON for %s: %s", what, sym, e)
        return None

    # -- splits (for split_only back-adjustment) -------------------------------
    def _fetch_splits(self, sym: str, start: date, end: date) -> list[dict]:
        """Split events in [start, end] as [{date, ratio}], ratio = new/old.
        Point-in-time: to=end, so a split with an ex-date after `end` is not
        seen. [] on any error or when the endpoint has no splits."""
        url = (
            f"{self.base_url}/splits/{sym}"
            f"?from={start.isoformat()}&to={end.isoformat()}"
            f"&api_token={self.api_key}&fmt=json"
        )
        raw = self._get_json(url, sym, "splits")
        if not isinstance(raw, list):
            return []
        out: list[dict] = []
        for row in raw:
            ratio = _parse_split_ratio(row.get("split"))
            d = row.get("date")
            if ratio is not None and d:
                out.append({"date": str(d), "ratio": ratio})
        return out

    @staticmethod
    def _split_factor(bar_date: str, splits: list[dict]) -> float:
        """Cumulative back-adjust factor for `bar_date`: product of split ratios
        whose ex-date is STRICTLY AFTER the bar (ISO date strings sort as dates).
        A bar on/after the most recent split has factor 1.0 (unchanged)."""
        factor = 1.0
        for s in splits:
            if s["date"] > bar_date:
                factor *= s["ratio"]
        return factor

    # -- raw bars + mode-adjusted close (volume always kept) -------------------
    def get_bars_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[dict]:
        """The last `lookback_days` daily bars on/before `end_date` (ascending),
        each {date, open, high, low, close, adjusted_close, volume, adj_close,
        split_factor} with native floats (None where the feed omits a field).
        `adj_close` is the ACTIVE-MODE adjusted close: raw close / split_factor
        in split_only, or `adjusted_close` in total_return. [] on any error."""
        if not self.api_key:
            log.warning("[eodhd-prices] EODHD_API_KEY not set -- returning no bars")
            return []
        start, end = self._window(end_date, lookback_days)
        sym = ticker if "." in ticker else f"{ticker}.US"
        url = (
            f"{self.base_url}/eod/{sym}"
            f"?from={start.isoformat()}&to={end.isoformat()}"
            f"&api_token={self.api_key}&fmt=json&order=a"
        )
        raw = self._get_json(url, sym, "EOD")
        if not isinstance(raw, list):
            if raw is not None:
                log.error("[eodhd-prices] unexpected EOD payload type %s for %s", type(raw), sym)
            return []

        splits = (
            self._fetch_splits(sym, start, end) if self.adjustment == PRICE_ADJ_SPLIT_ONLY else []
        )

        bars: list[dict] = []
        for row in raw:
            d = row.get("date")
            close = _safe_float(row.get("close"))
            adjusted_close = _safe_float(row.get("adjusted_close"))
            if self.adjustment == PRICE_ADJ_SPLIT_ONLY:
                factor = self._split_factor(str(d), splits) if d else 1.0
                adj_close = close / factor if close is not None else None
            else:
                factor = None
                adj_close = adjusted_close
            bars.append(
                {
                    "date": d,
                    "open": _safe_float(row.get("open")),
                    "high": _safe_float(row.get("high")),
                    "low": _safe_float(row.get("low")),
                    "close": close,
                    "adjusted_close": adjusted_close,
                    "volume": _safe_float(row.get("volume")),
                    "adj_close": adj_close,
                    "split_factor": factor,
                }
            )
        return bars[-int(lookback_days) :]

    # -- PriceProvider surface ---------------------------------------------------
    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        """POINT-IN-TIME closes in the ACTIVE ADJUSTMENT MODE: the last
        `lookback_days` `adj_close` values on/before `end_date` (ascending).
        Rows without a finite adj_close are dropped and logged -- never guessed."""
        bars = self.get_bars_asof(ticker, end_date, lookback_days)
        closes = [b["adj_close"] for b in bars if b.get("adj_close") is not None]
        if len(closes) != len(bars):
            log.warning(
                "[eodhd-prices] %s: dropped %d bar(s) without adj_close (%s) as-of %s",
                ticker,
                len(bars) - len(closes),
                self.adjustment,
                end_date,
            )
        if not bars:
            log.warning(
                "[eodhd-prices] %s returned no bars as-of %s (check ticker/plan/range)",
                ticker,
                end_date,
            )
        return closes

    def get_closes(self, ticker: str, lookback_days: int = 60) -> list[float]:
        """Latest `lookback_days` active-mode adjusted closes (as-of today)."""
        return self.get_closes_asof(ticker, date.today(), lookback_days)

    def get_news(self, ticker: str, limit: int = 10) -> list[dict]:
        """News is not served by this provider (the live news path is Polygon);
        reported unavailable, never fabricated."""
        log.debug("[eodhd-prices] news unavailable via EODHD price provider (%s)", ticker)
        return []
