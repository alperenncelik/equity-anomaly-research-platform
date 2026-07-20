"""test_execution_window.py -- EXPLORATORY intraday execution-window profile (network-free).

Covers: the minute-aggs fetch handles an aggs-shaped payload incl. next_url pagination; the
Corwin-Schultz and Roll estimators recover a KNOWN injected spread on a synthetic panel; ET bucket
assignment is correct across the session incl. DST; missing minute data is reported unavailable
(never fabricated); the durable cache guard (error/empty never cached, resume works, clean stop);
and JSON-safety of the profile payload.
"""

import json
import sys
import tempfile
from datetime import datetime, timezone

import numpy as np

from connectors.polygon_connector import PolygonClient
from execwindow.buckets import bucket_of
from execwindow.estimators import (
    corwin_schultz_bps,
    hl_range_bps,
    realized_vol_bps,
    roll_spread_bps,
)
from execwindow.minutecache import GuardedMinuteCache, MinuteFetchStopped
from execwindow.profile import build_execution_window_profile, parse_minute_bars

sys.path.insert(0, ".")

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _ms(iso_utc: str) -> int:
    return int(datetime.fromisoformat(iso_utc).replace(tzinfo=timezone.utc).timestamp() * 1000)


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._p


class _Session:
    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = []

    def get(self, url, timeout=None, **kw):
        self.payloads_idx = len(self.calls)
        self.calls.append(url)
        return _Resp(self.payloads[self.payloads_idx])


def test_minute_aggs_pagination_and_parser():
    def bar(t, c):
        return {"t": t, "o": c, "h": c + 0.1, "l": c - 0.1, "c": c, "v": 1000, "vw": c, "n": 5}
    page1 = {"results": [bar(1, 100.0), bar(2, 100.1)], "next_url": "https://api.polygon.io/v2/aggs/next?cursor=abc"}
    page2 = {"results": [bar(3, 100.2)]}  # no next_url -> stop
    sess = _Session([page1, page2])
    client = PolygonClient(api_key="KEY", session=sess)
    res = client.get_minute_aggs("AAPL", "2026-01-01", "2026-06-30")
    ok = len(res) == 3 and len(sess.calls) == 2  # both pages fetched
    ok &= "range/1/minute/2026-01-01/2026-06-30" in sess.calls[0]  # minute endpoint, our range
    ok &= "apiKey=KEY" in sess.calls[1]  # apiKey appended to next_url
    parsed = parse_minute_bars(res + [{"t": 4, "c": None}, {"c": 5.0}])  # drops bad rows
    ok &= len(parsed) == 3 and all(p["c"] > 0 for p in parsed)
    check("minute_aggs_pagination_and_parser", ok, f"n={len(res)} calls={len(sess.calls)}")


def test_estimators_recover_known_spread():
    # Corwin-Schultz: bars with H=P*(1+s/2), L=P*(1-s/2) encode a known relative spread s -> CS ~ s.
    s = 0.0010  # 10 bps
    highs = [100.0 * (1 + s / 2)] * 8
    lows = [100.0 * (1 - s / 2)] * 8
    cs = corwin_schultz_bps(highs, lows)
    ok = cs is not None and abs(cs - 10.0) < 0.5  # recovers ~10 bps
    ok &= abs(hl_range_bps(highs, lows, highs) - 10.0) < 0.2  # raw HL range = s too

    # Roll: a bid-ask bounce of half-spread h around a near-constant efficient price -> Roll ~ 2h.
    rng = np.random.default_rng(7)
    n, mid, spread_frac = 8000, 100.0, 0.0020  # 20 bps
    q = rng.choice([-1.0, 1.0], size=n)
    eff = mid + np.cumsum(rng.normal(0.0, 0.0004, n))  # tiny efficient drift, bounce dominates
    closes = eff + (spread_frac * mid / 2.0) * q
    roll = roll_spread_bps(closes)
    ok &= roll is not None and 15.0 < roll < 26.0  # recovers ~20 bps (noisy estimator)
    ok &= roll_spread_bps([100.0, 101.0, 102.0, 103.0, 104.0]) is None  # trending -> cov>=0 -> undefined
    ok &= realized_vol_bps([100.0, 100.0]) == 0.0  # flat -> zero realized vol
    check("estimators_recover_known_spread", ok, f"cs={cs:.2f} roll={roll:.2f}")


def test_bucketing_across_session_and_dst():
    # 09:30 ET open: 13:30 UTC in summer (EDT), 14:30 UTC in winter (EST) -- both -> the open bucket.
    ok = bucket_of(_ms("2026-07-09T13:30:00")) == "09:30-09:35"  # EDT
    ok &= bucket_of(_ms("2026-01-15T14:30:00")) == "09:30-09:35"  # EST (DST handled)
    ok &= bucket_of(_ms("2026-07-09T13:36:00")) == "09:35-10:00"
    ok &= bucket_of(_ms("2026-07-09T18:30:00")) == "14:00-15:00"  # 14:30 ET
    ok &= bucket_of(_ms("2026-07-09T19:50:00")) == "15:45-16:00"  # 15:50 ET close bucket
    ok &= bucket_of(_ms("2026-07-09T12:00:00")) is None  # 08:00 ET pre-market
    ok &= bucket_of(_ms("2026-07-09T20:30:00")) is None  # 16:30 ET post-market
    check("bucketing_across_session_and_dst", ok, "")


def _synthetic_bars(day: str, spread_frac: float):
    """A day of minute bars: 5 in the open bucket + 20 in 10:00-11:00, H/L encode `spread_frac`."""
    bars = []
    base = 100.0
    for m in range(5):  # 09:30..09:34 ET (EDT -> 13:30 UTC)
        c = base + 0.01 * m
        t = _ms(f"{day}T13:{30 + m:02d}:00")
        bars.append({"t": t, "o": c, "h": c * (1 + spread_frac / 2), "l": c * (1 - spread_frac / 2), "c": c, "v": 5000})
    for m in range(20):  # 10:00..10:19 ET (14:00 UTC)
        c = base + 0.005 * m
        t = _ms(f"{day}T14:{m:02d}:00")
        bars.append({"t": t, "o": c, "h": c * (1 + spread_frac / 4), "l": c * (1 - spread_frac / 4), "c": c, "v": 3000})
    return bars


def test_missing_data_unavailable_and_json_safe():
    # AAA has data (open spread wider than mid-day); BBB has NONE -> reported unavailable, not faked.
    bars = {
        "AAA": _synthetic_bars("2026-07-08", 0.0020) + _synthetic_bars("2026-07-09", 0.0020),
        "BBB": [],
    }
    rep = build_execution_window_profile(bars, window={"start": "2026-07-08", "end": "2026-07-09"}, source="test", reproduce="cmd", git_commit="abc")
    s = json.dumps(rep)  # must be JSON-safe (native floats / None)
    ok = rep["exploratory"] is True and rep["registered"] is False
    ok &= rep["per_name"]["BBB"] is None and "BBB" in rep["symbols_unavailable"]  # unavailable, not fabricated
    ok &= rep["n_symbols_with_data"] == 1
    open_cs = rep["aggregate_by_bucket"]["09:30-09:35"]["corwin_schultz_bps_mean"]
    mid_cs = rep["aggregate_by_bucket"]["10:00-11:00"]["corwin_schultz_bps_mean"]
    ok &= open_cs is not None and mid_cs is not None and open_cs > mid_cs  # wider spread at the open (by construction)
    ok &= "TRADES-ONLY" in rep["proxies_note"] and "NBBO" in rep["proxies_note"]  # proxy caveat present
    ok &= "GO" not in rep["conclusion"].upper().split() and "DSR" not in s and "PASS" not in s.upper()
    check("missing_data_unavailable_and_json_safe", ok, f"open_cs={open_cs:.1f} mid_cs={mid_cs:.1f}")


class _FakeClient:
    def __init__(self, table):
        self.table = table
        self.seen = []

    def get_minute_aggs(self, ticker, start, end):
        self.seen.append(ticker)
        v = self.table[ticker]
        if isinstance(v, Exception):
            raise v
        return v


def test_cache_guard_and_resume():
    tmp = tempfile.mkdtemp()
    def parse(raw):  # identity: raw already a parsed list
        return list(raw)

    # error -> None, not cached; empty -> [], not cached; success -> cached
    c1 = _FakeClient({"ERR": RuntimeError("boom"), "EMPTY": [], "OK": [{"t": 1, "c": 100.0}]})
    cache = GuardedMinuteCache(c1, "2026-01-01", "2026-06-30", parse, cache_dir=tmp, max_consecutive_failures=5)
    ok = cache.fetch("ERR") is None and cache.count_files() == 0  # error never cached
    ok &= cache.fetch("EMPTY") == [] and cache.count_files() == 0  # empty never cached
    got = cache.fetch("OK")
    ok &= got == [{"t": 1, "c": 100.0}] and cache.count_files() == 1  # success cached

    # resume: a fresh cache + a client that RAISES if called still returns OK from disk
    c2 = _FakeClient({"OK": RuntimeError("should not be called")})
    cache2 = GuardedMinuteCache(c2, "2026-01-01", "2026-06-30", parse, cache_dir=tmp)
    ok &= cache2.fetch("OK") == [{"t": 1, "c": 100.0}] and "OK" not in c2.seen  # served from cache

    # clean stop after sustained failures
    c3 = _FakeClient({"A": RuntimeError("x"), "B": RuntimeError("x")})
    stop = GuardedMinuteCache(c3, "2026-01-01", "2026-06-30", parse, cache_dir=tmp, max_consecutive_failures=2)
    stop.fetch("A")  # 1st failure -> None
    raised = False
    try:
        stop.fetch("B")  # 2nd -> clean stop
    except MinuteFetchStopped:
        raised = True
    ok &= raised
    check("cache_guard_and_resume", ok, "")


def _run_all():
    test_minute_aggs_pagination_and_parser()
    test_estimators_recover_known_spread()
    test_bucketing_across_session_and_dst()
    test_missing_data_unavailable_and_json_safe()
    test_cache_guard_and_resume()


if __name__ == "__main__":
    _run_all()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
