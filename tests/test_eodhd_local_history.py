"""test_eodhd_local_history.py -- OFFLINE tests for LocalEODHDProvider. Network-free:
a synthetic full-history raw file is seeded on disk; the provider must reproduce the
parent's POINT-IN-TIME split_only adjustment (splits bounded by the as-of date).
"""

from __future__ import annotations

import json
import os

from connectors.eodhd_local_history import LocalEODHDProvider


def _seed(tmp_path, sym="TEST.US"):
    # 15 weekdays of raw close=100, with a 2:1 split effective 2020-01-08.
    days = [f"2020-01-{d:02d}" for d in (1, 2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17, 20, 21)]
    eod = [
        {
            "date": d,
            "close": 100.0,
            "open": 100.0,
            "high": 100.0,
            "low": 100.0,
            "adjusted_close": 100.0,
            "volume": 1000,
        }
        for d in days
    ]
    payload = {"eod": eod, "splits": [{"date": "2020-01-08", "split": "2.000000/1.000000"}]}
    os.makedirs(tmp_path, exist_ok=True)
    with open(os.path.join(tmp_path, f"{sym}.json"), "w") as fh:
        json.dump(payload, fh)


def _prov(tmp_path):
    return LocalEODHDProvider(api_key="x", raw_dir=str(tmp_path), adjustment="split_only")


def _bar(bars, date):
    for b in bars:
        if b["date"] == date:
            return b
    return None


def test_point_in_time_before_split_no_adjustment(tmp_path):
    _seed(tmp_path)
    p = _prov(tmp_path)
    bars = p.get_bars_asof("TEST", "2020-01-07", 20)  # as-of BEFORE the 01-08 split
    assert bars, "expected bars"
    # No future split applied yet -> adj_close stays raw 100.
    for b in bars:
        assert abs(b["adj_close"] - 100.0) < 1e-9
    assert p.net_fetches == 0  # served from the seeded disk file, no network


def test_point_in_time_after_split_backadjusts_earlier_bars(tmp_path):
    _seed(tmp_path)
    p = _prov(tmp_path)
    bars = p.get_bars_asof("TEST", "2020-01-10", 20)  # as-of AFTER the split
    pre = _bar(bars, "2020-01-06")  # strictly before split ex-date -> /2
    at = _bar(bars, "2020-01-08")  # on ex-date -> factor 1
    post = _bar(bars, "2020-01-10")  # after -> factor 1
    assert pre is not None and at is not None and post is not None
    assert abs(pre["adj_close"] - 50.0) < 1e-9
    assert abs(at["adj_close"] - 100.0) < 1e-9
    assert abs(post["adj_close"] - 100.0) < 1e-9


def test_get_closes_asof_lookback_and_order(tmp_path):
    _seed(tmp_path)
    p = _prov(tmp_path)
    closes = p.get_closes_asof("TEST", "2020-01-07", 3)  # last 3 on/before 01-07, pre-split
    assert closes == [100.0, 100.0, 100.0]
