"""tests/test_eodhd_prices.py -- network-free tests for the additive EODHD EOD
price provider, its adjustment modes, and its wiring.

Covers:
  * EODHDPriceProvider: bar parsing (native floats, volume kept), the two
    adjustment modes -- split_only (raw close back-adjusted by SPLITS only,
    dividends KEPT; known-answer 20:1) and total_return (adjusted_close);
    trailing-lookback trim, .US suffixing, error paths (HTTP / non-JSON / no
    key -> [], never guessed); price_asof_tag per mode;
  * MarketDataService routing: default stays polygon (identical cache keys),
    injected/eodhd source is used and namespaced by tag, the two modes never
    share a SharedCache entry, get_bars_asof unavailable ([]) on sources
    without bars;
  * DiskCachedPriceProvider.get_bars_asof + wrap_if_enabled: full payload
    (incl. volume) cached; non-polygon tags get a suffixed cache dir.
"""

from __future__ import annotations

import requests

from backtest.cache import DEFAULT_CACHE_DIR, DiskCachedPriceProvider, wrap_if_enabled
from connectors.cache import SharedCache
from connectors.eodhd_connector import EODHDPriceProvider
from connectors.market_data import MarketDataService

# -- fake HTTP sessions -----------------------------------------------------------


class _Resp:
    def __init__(self, payload=None, status: int = 200, text: str = "", non_json: bool = False):
        self._payload = payload
        self.status_code = status
        self.text = text
        self._non_json = non_json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        if self._non_json:
            raise ValueError("not json")
        return self._payload


class _Session:
    """One response for every GET (splits endpoint -> same list, parsed to no
    valid splits, so a bare _Session yields split_only == raw close)."""

    def __init__(self, resp: _Resp):
        self.resp = resp
        self.calls: list[str] = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.resp


class _RouteSession:
    """Routes /eod/ vs /splits/ to distinct responses."""

    def __init__(self, eod: _Resp | None = None, splits: _Resp | None = None):
        self.eod = eod if eod is not None else _Resp([])
        self.splits = splits if splits is not None else _Resp([])
        self.calls: list[str] = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.splits if "/splits/" in url else self.eod


def _bars_payload():
    return [
        {"date": "2024-01-02", "open": 10.0, "high": 11.0, "low": 9.5,
         "close": 10.5, "adjusted_close": 5.25, "volume": 1000},
        {"date": "2024-01-03", "open": 10.5, "high": 12.0, "low": 10.0,
         "close": 11.0, "adjusted_close": 5.5, "volume": 2000},
        {"date": "2024-01-04", "open": 11.0, "high": 11.5, "low": 10.5,
         "close": 11.25, "adjusted_close": 5.625, "volume": 1500},
    ]  # fmt: skip


# -- provider: parsing + volume ---------------------------------------------------


def test_bars_parse_native_floats_and_keep_volume():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess)
    bars = p.get_bars_asof("AAPL", "2024-01-05", lookback_days=10)
    assert len(bars) == 3
    assert bars[0]["volume"] == 1000.0 and isinstance(bars[0]["volume"], float)
    assert bars[-1]["date"] == "2024-01-04"
    assert "AAPL.US" in sess.calls[0]  # .US suffix, EOD fetch first
    assert "order=a" in sess.calls[0]


def test_bars_trailing_lookback_trim():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess)
    bars = p.get_bars_asof("AAPL", "2024-01-05", lookback_days=2)
    assert [b["date"] for b in bars] == ["2024-01-03", "2024-01-04"]  # last 2, ascending


# -- provider: adjustment modes ---------------------------------------------------


def test_total_return_mode_uses_adjusted_close():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess, adjustment="total_return")
    assert p.price_asof_tag == "eodhd_total_return"
    assert p.get_closes_asof("AAPL", "2024-01-05", 10) == [5.25, 5.5, 5.625]  # adjusted_close


def test_split_only_known_answer_20to1():
    # raw closes 2000,2000,100,100 with a 20:1 split on 2024-01-04 ->
    # back-adjusting by splits ONLY yields a FLAT series (the split is the only
    # move). adjusted_close is deliberately different to prove it is ignored.
    eod = _Resp([
        {"date": "2024-01-02", "close": 2000.0, "adjusted_close": 1900.0, "volume": 10},
        {"date": "2024-01-03", "close": 2000.0, "adjusted_close": 1900.0, "volume": 11},
        {"date": "2024-01-04", "close": 100.0, "adjusted_close": 95.0, "volume": 12},
        {"date": "2024-01-05", "close": 100.0, "adjusted_close": 95.0, "volume": 13},
    ])  # fmt: skip
    splits = _Resp([{"date": "2024-01-04", "split": "20.000000/1.000000"}])
    p = EODHDPriceProvider(api_key="k", session=_RouteSession(eod, splits), adjustment="split_only")
    assert p.price_asof_tag == "eodhd_split_only"
    bars = p.get_bars_asof("AAPL", "2024-01-06", 10)
    assert [b["split_factor"] for b in bars] == [20.0, 20.0, 1.0, 1.0]  # strictly-after ex-date
    assert p.get_closes_asof("AAPL", "2024-01-06", 10) == [100.0, 100.0, 100.0, 100.0]


def test_split_only_keeps_dividends():
    # No split; adjusted_close (total-return) differs from raw close by the
    # dividend. split_only must return the RAW close (dividends KEPT), never
    # the dividend-adjusted value.
    eod = _Resp([
        {"date": "2024-03-01", "close": 100.0, "adjusted_close": 95.0, "volume": 5},
        {"date": "2024-03-04", "close": 101.0, "adjusted_close": 96.2, "volume": 6},
    ])  # fmt: skip
    sess = _RouteSession(eod, _Resp([]))  # no splits
    p_split = EODHDPriceProvider(api_key="k", session=sess, adjustment="split_only")
    assert p_split.get_closes_asof("AAPL", "2024-03-05", 10) == [100.0, 101.0]  # raw, div kept
    p_tr = EODHDPriceProvider(
        api_key="k", session=_RouteSession(eod, _Resp([])), adjustment="total_return"
    )
    assert p_tr.get_closes_asof("AAPL", "2024-03-05", 10) == [95.0, 96.2]  # div removed


def test_default_mode_is_split_only():
    p = EODHDPriceProvider(api_key="k", session=_Session(_Resp([])))
    assert p.adjustment == "split_only" and p.price_asof_tag == "eodhd_split_only"


def test_unknown_mode_falls_back_to_split_only():
    p = EODHDPriceProvider(api_key="k", session=_Session(_Resp([])), adjustment="nonsense")
    assert p.adjustment == "split_only"


# -- provider: error paths --------------------------------------------------------


def test_http_error_and_non_json_return_empty_never_guess():
    p_err = EODHDPriceProvider(api_key="k", session=_Session(_Resp(status=403, text="denied")))
    assert p_err.get_bars_asof("AAPL", "2024-01-05") == []
    assert p_err.get_closes_asof("AAPL", "2024-01-05") == []
    p_bad = EODHDPriceProvider(api_key="k", session=_Session(_Resp(non_json=True)))
    assert p_bad.get_bars_asof("AAPL", "2024-01-05") == []
    p_dict = EODHDPriceProvider(api_key="k", session=_Session(_Resp({"oops": 1})))
    assert p_dict.get_bars_asof("AAPL", "2024-01-05") == []


def test_split_fetch_error_leaves_prices_unadjusted_not_guessed():
    # EOD OK, splits endpoint errors -> no splits applied (factor 1), raw close
    # returned; never fabricated.
    eod = _Resp([{"date": "2024-01-02", "close": 100.0, "adjusted_close": 90.0, "volume": 1}])
    p = EODHDPriceProvider(
        api_key="k", session=_RouteSession(eod, _Resp(status=500)), adjustment="split_only"
    )
    assert p.get_closes_asof("AAPL", "2024-01-05", 10) == [100.0]


def test_missing_key_returns_empty():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="", session=sess)
    assert p.get_bars_asof("AAPL", "2024-01-05") == []
    assert sess.calls == []  # never hit the network without a key


def test_news_reported_unavailable():
    p = EODHDPriceProvider(api_key="k", session=_Session(_Resp(_bars_payload())))
    assert p.get_news("AAPL") == []


# -- service routing --------------------------------------------------------------


class _FakePrices:
    """Minimal PriceProvider fake with distinguishable values."""

    def __init__(self, tag: float, with_bars: bool = False, price_asof_tag: str | None = None):
        self.tag = tag
        self.asof_calls: list[tuple] = []
        if price_asof_tag is not None:
            self.price_asof_tag = price_asof_tag
        if with_bars:
            self.get_bars_asof = self._bars  # type: ignore[method-assign]

    def get_closes(self, ticker, lookback_days=60):
        return [self.tag]

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        self.asof_calls.append((ticker, str(end_date), lookback_days))
        return [self.tag, self.tag + 1.0]

    def _bars(self, ticker, end_date, lookback_days=60):
        return [{"date": str(end_date), "adj_close": self.tag, "volume": 7.0}]

    def get_news(self, ticker, limit=10):
        return []


class _FakeEarnings:
    def get_earnings_calendar(self, lookback_days):
        return []

    def get_fundamentals(self, ticker):
        return {}


class _FakeMacro:
    def get_series_latest(self, series_id, fallback=0.0):
        return fallback


def _service(**kw) -> MarketDataService:
    return MarketDataService(
        polygon=kw.pop("polygon", _FakePrices(1.0)),
        eodhd=_FakeEarnings(),
        fred=_FakeMacro(),
        cache=SharedCache(),
        **kw,
    )


def test_service_default_source_stays_polygon():
    poly = _FakePrices(1.0)
    svc = _service(polygon=poly)
    assert svc.price_asof_source == "polygon" and svc.price_asof_tag == "polygon"
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [1.0, 2.0]
    assert poly.asof_calls == [("AAPL", "2024-01-05", 5)]


def test_service_injected_source_uses_provider_tag():
    poly = _FakePrices(1.0)
    alt = _FakePrices(9.0, with_bars=True, price_asof_tag="eodhd_split_only")
    svc = _service(polygon=poly, price_asof=alt, price_asof_source="eodhd")
    assert svc.price_asof_tag == "eodhd_split_only"  # provider tag preferred
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [9.0, 10.0]
    assert poly.asof_calls == []  # polygon untouched
    assert svc.get_bars_asof("AAPL", "2024-01-05", 5)[0]["volume"] == 7.0


def test_service_source_and_mode_build_eodhd_provider():
    svc = _service(price_asof_source="eodhd", price_asof_adjustment="total_return")
    assert type(svc._price_asof).__name__ == "EODHDPriceProvider"
    assert svc.price_asof_source == "eodhd" and svc.price_asof_tag == "eodhd_total_return"


def test_service_modes_never_share_cache_entry():
    # Two services, same SharedCache, different modes -> distinct keys, so a
    # split_only value can never be served for a total_return request.
    cache = SharedCache()
    split = _FakePrices(1.0, price_asof_tag="eodhd_split_only")
    total = _FakePrices(2.0, price_asof_tag="eodhd_total_return")
    svc_s = MarketDataService(
        polygon=_FakePrices(0.0), eodhd=_FakeEarnings(), fred=_FakeMacro(),
        cache=cache, price_asof=split, price_asof_source="eodhd",
    )  # fmt: skip
    svc_t = MarketDataService(
        polygon=_FakePrices(0.0), eodhd=_FakeEarnings(), fred=_FakeMacro(),
        cache=cache, price_asof=total, price_asof_source="eodhd",
    )  # fmt: skip
    assert svc_s.get_closes_asof("AAPL", "2024-01-05", 5) == [1.0, 2.0]
    assert svc_t.get_closes_asof("AAPL", "2024-01-05", 5) == [2.0, 3.0]  # not the cached split val


def test_service_unknown_source_falls_back_to_polygon():
    poly = _FakePrices(3.0)
    svc = _service(polygon=poly, price_asof_source="bloomberg")
    assert svc.price_asof_source == "polygon" and svc.price_asof_tag == "polygon"
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [3.0, 4.0]


def test_service_bars_unavailable_on_sources_without_bars():
    svc = _service(polygon=_FakePrices(1.0))  # fake has no get_bars_asof
    assert svc.get_bars_asof("AAPL", "2024-01-05", 5) == []


# -- disk cache -------------------------------------------------------------------


def test_disk_cache_bars_roundtrip_keeps_volume(tmp_path):
    prov = _FakePrices(5.0, with_bars=True)
    cached = DiskCachedPriceProvider(prov, cache_dir=str(tmp_path))
    first = cached.get_bars_asof("AAPL", "2024-01-05", 3)
    assert first[0]["volume"] == 7.0
    assert cached.misses == 1
    second = cached.get_bars_asof("AAPL", "2024-01-05", 3)
    assert second == first and cached.hits == 1  # served from disk


def test_disk_cache_bars_empty_sentinel(tmp_path):
    class _NoBars:
        def get_bars_asof(self, ticker, end_date, lookback_days=60):
            return []

    cached = DiskCachedPriceProvider(_NoBars(), cache_dir=str(tmp_path))
    assert cached.get_bars_asof("AAPL", "2024-01-05", 3) == []
    assert cached.get_bars_asof("AAPL", "2024-01-05", 3) == []
    assert cached.hits == 1 and cached.misses == 1  # empty cached, not refetched


def test_disk_cache_bars_unsupported_provider(tmp_path):
    cached = DiskCachedPriceProvider(_FakePrices(1.0), cache_dir=str(tmp_path))
    assert cached.get_bars_asof("AAPL", "2024-01-05", 3) == []


def test_wrap_if_enabled_namespaces_by_tag():
    svc_poly = _service(polygon=_FakePrices(1.0))
    svc_split = _service(
        polygon=_FakePrices(1.0),
        price_asof=_FakePrices(2.0, price_asof_tag="eodhd_split_only"),
        price_asof_source="eodhd",
    )
    svc_total = _service(
        polygon=_FakePrices(1.0),
        price_asof=_FakePrices(2.0, price_asof_tag="eodhd_total_return"),
        price_asof_source="eodhd",
    )
    assert wrap_if_enabled(svc_poly).cache_dir == DEFAULT_CACHE_DIR  # historical layout
    assert wrap_if_enabled(svc_split).cache_dir == f"{DEFAULT_CACHE_DIR}_eodhd_split_only"
    assert wrap_if_enabled(svc_total).cache_dir == f"{DEFAULT_CACHE_DIR}_eodhd_total_return"
    assert wrap_if_enabled(svc_split, cache_dir="custom_dir").cache_dir == "custom_dir"
    assert wrap_if_enabled(svc_poly, enabled=False) is svc_poly
