"""tests/test_eodhd_prices.py -- network-free tests for the additive EODHD EOD
price provider and its wiring.

Covers:
  * EODHDPriceProvider: bar parsing (native floats, volume kept), adjusted
    closes (adjusted_close, NOT close), trailing-lookback trim, .US suffixing,
    error paths (HTTP error / non-JSON / no key -> [], never guessed);
  * MarketDataService routing: default stays polygon (identical cache keys),
    injected/eodhd source is used and namespaced, get_bars_asof reports
    unavailable ([]) on sources without bars;
  * DiskCachedPriceProvider.get_bars_asof: full payload (incl. volume) cached
    to disk, second call is a hit, empty result cached as the None sentinel;
  * wrap_if_enabled: non-polygon sources get a suffixed DEFAULT cache dir.
"""

from __future__ import annotations

import requests

from backtest.cache import DEFAULT_CACHE_DIR, DiskCachedPriceProvider, wrap_if_enabled
from connectors.cache import SharedCache
from connectors.eodhd_connector import EODHDPriceProvider
from connectors.market_data import MarketDataService

# -- fake HTTP session ------------------------------------------------------------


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
    def __init__(self, resp: _Resp):
        self.resp = resp
        self.calls: list[str] = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.resp


def _bars_payload():
    return [
        {
            "date": "2024-01-02",
            "open": 10.0,
            "high": 11.0,
            "low": 9.5,
            "close": 10.5,
            "adjusted_close": 5.25,
            "volume": 1000,
        },
        {
            "date": "2024-01-03",
            "open": 10.5,
            "high": 12.0,
            "low": 10.0,
            "close": 11.0,
            "adjusted_close": 5.5,
            "volume": 2000,
        },
        {
            "date": "2024-01-04",
            "open": 11.0,
            "high": 11.5,
            "low": 10.5,
            "close": 11.25,
            "adjusted_close": 5.625,
            "volume": 1500,
        },
    ]


# -- provider -----------------------------------------------------------------------


def test_bars_parse_native_floats_and_keep_volume():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess)
    bars = p.get_bars_asof("AAPL", "2024-01-05", lookback_days=10)
    assert len(bars) == 3
    assert bars[0]["volume"] == 1000.0 and isinstance(bars[0]["volume"], float)
    assert bars[-1]["date"] == "2024-01-04"
    assert "AAPL.US" in sess.calls[0]  # .US suffix applied
    assert "order=a" in sess.calls[0]


def test_bars_trailing_lookback_trim():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess)
    bars = p.get_bars_asof("AAPL", "2024-01-05", lookback_days=2)
    assert [b["date"] for b in bars] == ["2024-01-03", "2024-01-04"]  # last 2, ascending


def test_closes_use_adjusted_close_not_close():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="k", session=sess)
    closes = p.get_closes_asof("AAPL", "2024-01-05", lookback_days=10)
    assert closes == [5.25, 5.5, 5.625]  # adjusted_close, not close


def test_http_error_and_non_json_return_empty_never_guess():
    p_err = EODHDPriceProvider(api_key="k", session=_Session(_Resp(status=403, text="denied")))
    assert p_err.get_bars_asof("AAPL", "2024-01-05") == []
    assert p_err.get_closes_asof("AAPL", "2024-01-05") == []
    p_bad = EODHDPriceProvider(api_key="k", session=_Session(_Resp(non_json=True)))
    assert p_bad.get_bars_asof("AAPL", "2024-01-05") == []
    p_dict = EODHDPriceProvider(api_key="k", session=_Session(_Resp({"oops": 1})))
    assert p_dict.get_bars_asof("AAPL", "2024-01-05") == []


def test_missing_key_returns_empty():
    sess = _Session(_Resp(_bars_payload()))
    p = EODHDPriceProvider(api_key="", session=sess)
    assert p.get_bars_asof("AAPL", "2024-01-05") == []
    assert sess.calls == []  # never hit the network without a key


def test_news_reported_unavailable():
    p = EODHDPriceProvider(api_key="k", session=_Session(_Resp(_bars_payload())))
    assert p.get_news("AAPL") == []


# -- service routing -------------------------------------------------------------------


class _FakePrices:
    """Minimal PriceProvider fake with distinguishable values."""

    def __init__(self, tag: float, with_bars: bool = False):
        self.tag = tag
        self.asof_calls: list[tuple] = []
        if with_bars:
            self.get_bars_asof = self._bars  # type: ignore[method-assign]

    def get_closes(self, ticker, lookback_days=60):
        return [self.tag]

    def get_closes_asof(self, ticker, end_date, lookback_days=60):
        self.asof_calls.append((ticker, str(end_date), lookback_days))
        return [self.tag, self.tag + 1.0]

    def _bars(self, ticker, end_date, lookback_days=60):
        return [{"date": str(end_date), "adjusted_close": self.tag, "volume": 7.0}]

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
    assert svc.price_asof_source == "polygon"
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [1.0, 2.0]
    assert poly.asof_calls == [("AAPL", "2024-01-05", 5)]


def test_service_injected_source_is_used_not_polygon():
    poly = _FakePrices(1.0)
    alt = _FakePrices(9.0, with_bars=True)
    svc = _service(polygon=poly, price_asof=alt, price_asof_source="eodhd")
    assert svc.price_asof_source == "eodhd"
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [9.0, 10.0]
    assert poly.asof_calls == []  # polygon untouched
    bars = svc.get_bars_asof("AAPL", "2024-01-05", 5)
    assert bars and bars[0]["volume"] == 7.0


def test_service_source_flag_builds_eodhd_provider():
    svc = _service(price_asof_source="eodhd")
    assert svc.price_asof_source == "eodhd"
    assert type(svc._price_asof).__name__ == "EODHDPriceProvider"


def test_service_unknown_source_falls_back_to_polygon():
    poly = _FakePrices(3.0)
    svc = _service(polygon=poly, price_asof_source="bloomberg")
    assert svc.price_asof_source == "polygon"
    assert svc.get_closes_asof("AAPL", "2024-01-05", 5) == [3.0, 4.0]


def test_service_bars_unavailable_on_sources_without_bars():
    svc = _service(polygon=_FakePrices(1.0))  # fake has no get_bars_asof
    assert svc.get_bars_asof("AAPL", "2024-01-05", 5) == []


# -- disk cache -----------------------------------------------------------------------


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


def test_wrap_if_enabled_namespaces_non_polygon_sources():
    svc_poly = _service(polygon=_FakePrices(1.0))
    svc_eodhd = _service(
        polygon=_FakePrices(1.0), price_asof=_FakePrices(2.0), price_asof_source="eodhd"
    )
    w_poly = wrap_if_enabled(svc_poly)
    w_eodhd = wrap_if_enabled(svc_eodhd)
    assert w_poly.cache_dir == DEFAULT_CACHE_DIR  # historical layout unchanged
    assert w_eodhd.cache_dir == f"{DEFAULT_CACHE_DIR}_eodhd"
    explicit = wrap_if_enabled(svc_eodhd, cache_dir="custom_dir")
    assert explicit.cache_dir == "custom_dir"  # explicit dir always wins
    assert wrap_if_enabled(svc_poly, enabled=False) is svc_poly
