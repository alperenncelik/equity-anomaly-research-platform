"""test_pituniverse.py -- OFFLINE tests for the PIT universe builder. Network-free: a fake
price lookup (dict of synthetic bars). Covers PIT invariance, delisted inclusion, type
exclusion, deterministic ordering + tie-breaking, tier bands, insufficient-history
exclusion, churn, and the calendar helpers.
"""

from __future__ import annotations

from datetime import date, timedelta

from pituniverse.builder import (
    build_snapshot,
    churn,
    eligible_dollar_volume,
    include_symbol,
    is_included_type,
    manifest_row,
    next_quarter_start,
    passes_price_sanity,
    price_lookup_from_window,
    quarter_ends,
    rank_and_tier,
    tier_for_rank,
)
from pituniverse.params import MIN_TRADING_DAYS, TIER3_MAX


def _weekdays_ending(qend: str, n: int) -> list[str]:
    d = date.fromisoformat(qend)
    out: list[str] = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return list(reversed(out))


def _bars(qend: str, n: int, close: float, volume: float) -> list[dict]:
    return [{"date": dt, "close": close, "volume": volume} for dt in _weekdays_ending(qend, n)]


def _lookup(prices: dict):
    return lambda code: prices.get(code, [])


# -- type exclusion + ranking + tiers ------------------------------------------


def test_type_exclusion_and_ranking():
    Q = "2020-03-31"
    rows = [
        {"Code": "AAA", "Type": "Common Stock", "delisted": False},
        {"Code": "BBB", "Type": "Common Stock", "delisted": False},
        {"Code": "ETFX", "Type": "ETF", "delisted": False},
        {"Code": "FND", "Type": "FUND", "delisted": False},
        {"Code": "PFD", "Type": "Preferred Stock", "delisted": False},
    ]
    prices = {
        "AAA": _bars(Q, 70, 10.0, 1000),  # dv 10,000
        "BBB": _bars(Q, 70, 10.0, 2000),  # dv 20,000 -> ranks first
        "ETFX": _bars(Q, 70, 10.0, 9_999_999),
        "FND": _bars(Q, 70, 10.0, 9_999_999),
        "PFD": _bars(Q, 70, 10.0, 9_999_999),
    }
    snap = build_snapshot(Q, rows, _lookup(prices))
    assert [m["code"] for m in snap["members"]] == ["BBB", "AAA"]  # funds/ETF/preferred dropped
    assert [m["rank"] for m in snap["members"]] == [1, 2]
    assert all(m["tier"] == 1 for m in snap["members"])
    assert snap["effective_for_quarter_start"] == "2020-04-01"


def test_is_included_type():
    assert is_included_type("Common Stock")
    assert is_included_type("common stock")
    assert not is_included_type("ETF")
    assert not is_included_type("FUND")
    assert not is_included_type(None)


# -- deterministic ordering + tie-break ----------------------------------------


def test_tie_break_by_code_ascending_independent_of_input_order():
    Q = "2020-03-31"
    rows = [
        {"Code": "ZZZ", "Type": "Common Stock", "delisted": False},
        {"Code": "AAA", "Type": "Common Stock", "delisted": False},
        {"Code": "MMM", "Type": "Common Stock", "delisted": False},
    ]
    prices = {c["Code"]: _bars(Q, 70, 5.0, 1000) for c in rows}  # identical dollar volume
    snap = build_snapshot(Q, rows, _lookup(prices))
    assert [m["code"] for m in snap["members"]] == ["AAA", "MMM", "ZZZ"]


# -- delisted inclusion --------------------------------------------------------


def test_delisted_included_and_flagged():
    Q = "2020-03-31"
    rows = [
        {"Code": "LIVE", "Type": "Common Stock", "delisted": False},
        {"Code": "DEAD", "Type": "Common Stock", "delisted": True},
    ]
    prices = {"LIVE": _bars(Q, 70, 10.0, 1000), "DEAD": _bars(Q, 70, 10.0, 5000)}
    snap = build_snapshot(Q, rows, _lookup(prices))
    codes = {m["code"]: m for m in snap["members"]}
    assert "DEAD" in codes and codes["DEAD"]["delisted"] is True
    assert manifest_row(snap)["n_delisted_included"] == 1


# -- insufficient history ------------------------------------------------------


def test_insufficient_history_excluded():
    Q = "2020-03-31"
    rows = [{"Code": "SHORT", "Type": "Common Stock", "delisted": False}]
    prices = {"SHORT": _bars(Q, MIN_TRADING_DAYS - 1, 10.0, 1000)}  # 62 bars < 63
    snap = build_snapshot(Q, rows, _lookup(prices))
    assert snap["members"] == []
    assert eligible_dollar_volume(prices["SHORT"], Q) is None


# -- PIT invariance ------------------------------------------------------------


def test_pit_invariance_appending_post_Q_data():
    Q = "2020-03-31"
    rows = [
        {"Code": "AAA", "Type": "Common Stock", "delisted": False},
        {"Code": "BBB", "Type": "Common Stock", "delisted": False},
    ]
    base = {"AAA": _bars(Q, 70, 10.0, 1000), "BBB": _bars(Q, 70, 10.0, 3000)}
    snap1 = build_snapshot(Q, rows, _lookup(base))
    # append post-Q bars with huge volume -- must NOT change the Q snapshot
    ext = {k: list(v) for k, v in base.items()}
    ext["AAA"] = ext["AAA"] + [
        {"date": "2020-04-01", "close": 999.0, "volume": 9_999_999},
        {"date": "2020-04-02", "close": 999.0, "volume": 9_999_999},
    ]
    snap2 = build_snapshot(Q, rows, _lookup(ext))
    assert snap1["members"] == snap2["members"]


# -- tier bands ----------------------------------------------------------------


def test_tier_for_rank_bands():
    assert tier_for_rank(1) == 1
    assert tier_for_rank(500) == 1
    assert tier_for_rank(501) == 2
    assert tier_for_rank(1500) == 2
    assert tier_for_rank(1501) == 3
    assert tier_for_rank(3000) == 3
    assert tier_for_rank(3001) is None


def test_rank_and_tier_drops_beyond_tier3_max():
    entries = [(f"S{i:05d}", float(1_000_000 - i), False) for i in range(TIER3_MAX + 2)]
    ranked = rank_and_tier(entries)
    assert len(ranked) == TIER3_MAX
    assert ranked[-1]["rank"] == TIER3_MAX and ranked[-1]["tier"] == 3


# -- churn + calendar ----------------------------------------------------------


def test_churn():
    assert churn(["A", "B", "C"], ["B", "C", "D"]) == {"added": 1, "removed": 1, "retained": 2}


def test_price_lookup_from_window_recency_and_snapshot():
    Q = "2020-03-31"
    days = _weekdays_ending(Q, MIN_TRADING_DAYS)  # exactly 63 market days ending at Q
    # LIVE trades all 63 days; THIN only the last 10 (delisted-then-relisted-ish / partial);
    # STALE only the first 10 days of the window (stopped trading -> not recent).
    window = []
    for i, d in enumerate(days):
        day = {"LIVE": {"close": 10.0, "volume": 3000}}
        if i >= MIN_TRADING_DAYS - 10:
            day["THIN"] = {"close": 10.0, "volume": 9000}
        if i < 10:
            day["STALE"] = {"close": 10.0, "volume": 9_999_999}
        window.append((d, day))
    lookup = price_lookup_from_window(window)
    assert len(lookup("LIVE")) == MIN_TRADING_DAYS
    assert len(lookup("THIN")) == 10
    assert len(lookup("STALE")) == 10
    rows = [
        {"Code": "LIVE", "Type": "Common Stock", "delisted": False},
        {"Code": "THIN", "Type": "Common Stock", "delisted": False},
        {"Code": "STALE", "Type": "Common Stock", "delisted": True},
    ]
    snap = build_snapshot(Q, rows, lookup)
    # only LIVE has >= 63 bars in the trailing window -> only LIVE ranks (recency enforced)
    assert [m["code"] for m in snap["members"]] == ["LIVE"]


def test_include_symbol_exchange_filter():
    # common stock on a major exchange -> kept (delisted or not, ISIN or not)
    assert include_symbol({"Type": "Common Stock", "Exchange": "NASDAQ", "Isin": "US0231351067"})
    assert include_symbol(
        {"Type": "Common Stock", "Exchange": "NYSE", "Isin": None}
    )  # no-ISIN kept
    # OTC / PINK / "US" aggregate -> dropped
    assert not include_symbol({"Type": "Common Stock", "Exchange": "PINK"})
    assert not include_symbol({"Type": "Common Stock", "Exchange": "OTCGREY"})
    assert not include_symbol({"Type": "Common Stock", "Exchange": "US"})  # VJC's bucket
    # non-common -> dropped
    assert not include_symbol({"Type": "ETF", "Exchange": "NYSE ARCA"})


def test_passes_price_sanity():
    # no-ISIN + absurd price -> mis-scaled data error -> dropped (KBC/CDO/VJC)
    assert not passes_price_sanity(15500.0, has_isin=False)
    assert not passes_price_sanity(122333.0, has_isin=False)
    # ISIN-bearing high price -> exempt (BRK-A)
    assert passes_price_sanity(600000.0, has_isin=True)
    # normal no-ISIN price -> kept (legit delisted no-ISIN names, survivorship)
    assert passes_price_sanity(42.0, has_isin=False)
    assert passes_price_sanity(None, has_isin=False)  # unknown -> not dropped


def test_calendar_helpers():
    assert next_quarter_start("2020-03-31") == "2020-04-01"
    assert next_quarter_start("2020-12-31") == "2021-01-01"
    assert quarter_ends(2020, "2020-12-31") == [
        "2020-03-31",
        "2020-06-30",
        "2020-09-30",
        "2020-12-31",
    ]
    assert quarter_ends(2020, "2020-07-15") == ["2020-03-31", "2020-06-30"]
