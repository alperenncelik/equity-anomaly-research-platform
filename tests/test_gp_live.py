"""test_gp_live.py -- LIVE GP quality strategy (network-free).

Synthetic fundamentals + sectors. Asserts GP ranking + quintile membership,
sector- & dollar-neutrality, the committed cogs/assets data-hygiene drop, and the
top-K per-leg tradability cap. The factor definition is the frozen qualfactor one.
"""

import json
import os
import sys
import tempfile

from strategies.gp_live import (
    _cap_legs,
    current_universe,
    current_universe_sectors,
    load_live_sectors,
    run_gp_strategy,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _row(rev, cogs, assets):
    return {"total_revenue": rev, "cost_of_revenue": cogs, "total_assets": assets}


def _universe(sector, n, gp_lo=0.0, gp_hi=0.4):
    """n names in one sector with GP linearly spaced in [gp_lo, gp_hi]
    (assets=1000 so GP = (rev-cogs)/1000)."""
    funds, secs = {}, {}
    for i in range(n):
        gp = gp_lo + (gp_hi - gp_lo) * i / (n - 1)
        rev, cogs, assets = 1000.0, 1000.0 - gp * 1000.0, 1000.0  # (rev-cogs)/assets = gp
        tk = f"{sector[0]}{i:02d}"
        funds[tk] = _row(rev, cogs, assets)
        secs[tk] = sector
    return funds, secs


def _signed_net(sigs):
    # size_usd is a POSITIVE magnitude; direction comes from side.
    return sum(s["size_usd"] * (1 if s["side"] == "long" else -1) for s in sigs)


def _leg_weight(sigs, side):
    return sum(s["weight"] for s in sigs if s["side"] == side)


def test_ranking_quintiles_and_dollar_neutral():
    # One sector, 10 names, GP increasing with index. Quintile (k=2): long top 2
    # (highest GP), short bottom 2 (lowest). No cap binds (max_names_per_leg large).
    funds, secs = _universe("Tech", 10)
    sigs = run_gp_strategy(funds, secs, capital_usd=100_000.0, max_names_per_leg=99)
    longs = {s["ticker"] for s in sigs if s["side"] == "long"}
    shorts = {s["ticker"] for s in sigs if s["side"] == "short"}
    ok = longs == {"T08", "T09"} and shorts == {"T00", "T01"}
    ok &= abs(_signed_net(sigs)) < 1e-6  # dollar-neutral (signed by side)
    ok &= abs(_leg_weight(sigs, "long") - 0.5) < 1e-9  # 0.5 long leg
    ok &= all(s["weight"] > 0 and s["size_usd"] > 0 for s in sigs)  # POSITIVE magnitudes
    ok &= all(s["strategy"] == "gp" for s in sigs)
    ok &= all(abs(s["size_usd"] - s["weight"] * 100_000.0) < 0.01 for s in sigs)  # sizing
    check(
        "ranking_quintiles_and_dollar_neutral", ok, f"longs={sorted(longs)} shorts={sorted(shorts)}"
    )


def test_sector_neutral_when_cap_does_not_bind():
    # Two sectors x 10 names each -> quintile per sector -> longs/shorts balanced by
    # sector (2 per sector per leg). Dollar-neutral and sector-balanced by name count.
    ft, st = _universe("Tech", 10)
    fe, se = _universe("Energy", 10)
    funds = {**ft, **fe}
    secs = {**st, **se}
    sigs = run_gp_strategy(funds, secs, 100_000.0, max_names_per_leg=99)
    longs = [s["ticker"] for s in sigs if s["side"] == "long"]
    shorts = [s["ticker"] for s in sigs if s["side"] == "short"]
    n_long_tech = sum(1 for t in longs if t.startswith("T"))
    n_long_en = sum(1 for t in longs if t.startswith("E"))
    ok = n_long_tech == 2 and n_long_en == 2 and len(longs) == 4 and len(shorts) == 4
    ok &= abs(_signed_net(sigs)) < 1e-6
    check(
        "sector_neutral_when_cap_does_not_bind", ok, f"long_tech={n_long_tech} long_en={n_long_en}"
    )


def test_cogs_and_assets_hygiene_drop():
    # COGS-null and non-positive assets names are dropped (never GP=revenue/assets).
    funds, secs = _universe("Tech", 8)
    funds["BADCOGS"] = {"total_revenue": 1000.0, "cost_of_revenue": None, "total_assets": 5000.0}
    funds["BADASSET"] = {"total_revenue": 1000.0, "cost_of_revenue": 600.0, "total_assets": 0.0}
    secs["BADCOGS"] = "Tech"
    secs["BADASSET"] = "Tech"
    sigs = run_gp_strategy(funds, secs, 100_000.0, max_names_per_leg=99)
    traded = {s["ticker"] for s in sigs}
    ok = "BADCOGS" not in traded and "BADASSET" not in traded
    check("cogs_and_assets_hygiene_drop", ok, f"traded={sorted(traded)}")


def test_top_k_cap_per_leg_and_dollar_neutral():
    # 30 names, quintile long/short = 6 each; cap to top-3 by |GP| per leg.
    funds, secs = _universe("Tech", 30)
    sigs = run_gp_strategy(funds, secs, 100_000.0, max_names_per_leg=3)
    longs = [s for s in sigs if s["side"] == "long"]
    shorts = [s for s in sigs if s["side"] == "short"]
    # the 3 highest-GP names are T29,T28,T27; the 3 lowest are T00,T01,T02
    long_tk = {s["ticker"] for s in longs}
    short_tk = {s["ticker"] for s in shorts}
    ok = long_tk == {"T27", "T28", "T29"} and short_tk == {"T00", "T01", "T02"}
    ok &= len(longs) == 3 and len(shorts) == 3
    ok &= abs(_signed_net(sigs)) < 1e-6  # still dollar-neutral
    ok &= abs(longs[0]["weight"] - (0.5 / 3)) < 1e-6  # each long name = 0.5/3 (6-dp rounded)
    check(
        "top_k_cap_per_leg_and_dollar_neutral",
        ok,
        f"longs={sorted(long_tk)} shorts={sorted(short_tk)}",
    )


def test_cap_legs_no_cap_when_k_nonpositive():
    # _cap_legs returns SIGNED weights internally (run_gp_strategy converts to magnitude).
    w = {"A": 0.25, "B": 0.25, "C": -0.25, "D": -0.25}
    gp = {"A": 0.4, "B": 0.3, "C": 0.1, "D": 0.05}
    sec = {"A": "S", "B": "S", "C": "S", "D": "S"}
    out = _cap_legs(w, gp, sec, 0)  # k<=0 -> no cap; re-weight both legs to 0.5
    ok = set(out) == {"A", "B", "C", "D"} and abs(sum(out.values())) < 1e-9
    ok &= abs(out["A"] - 0.25) < 1e-9 and abs(out["C"] + 0.25) < 1e-9
    check("cap_legs_no_cap_when_k_nonpositive", ok, f"out={out}")


def test_cap_is_sector_balanced_per_leg():
    # Two sectors; GP arranged so a GLOBAL top-K cap would tilt sectors (Tech has the
    # most extreme longs, Energy the most extreme shorts). The sector-balanced cap must
    # keep per-sector long count == short count -> zero per-sector net names.
    # Tech: high GP (longs strong); Energy: low GP (shorts strong).
    ft, st = _universe("Tech", 10, gp_lo=0.30, gp_hi=0.60)
    fe, se = _universe("Energy", 10, gp_lo=-0.10, gp_hi=0.20)
    funds, secs = {**ft, **fe}, {**st, **se}
    sigs = run_gp_strategy(funds, secs, 100_000.0, max_names_per_leg=2)  # 2 pairs total
    from collections import Counter

    long_sec = Counter(secs[s["ticker"]] for s in sigs if s["side"] == "long")
    short_sec = Counter(secs[s["ticker"]] for s in sigs if s["side"] == "short")
    # every sector present must have EQUAL long and short counts (net names == 0)
    ok = all(long_sec.get(k, 0) == short_sec.get(k, 0) for k in set(long_sec) | set(short_sec))
    ok &= abs(_signed_net(sigs)) < 1e-6  # dollar-neutral
    check("cap_is_sector_balanced_per_leg", ok, f"long={dict(long_sec)} short={dict(short_sec)}")


# ── committed live universe (runtime-safe, no data/ dependency) ─────────────────
def test_current_universe_committed_file_nonempty():
    # The DEFAULT committed file (universe/live_tier1_2.json) loads a big, sorted,
    # deduped, non-empty list -- the live container reads this, not data/.
    u = current_universe()
    ok = (
        len(u) >= 100
        and u == sorted(u)
        and len(u) == len(set(u))
        and all(isinstance(t, str) for t in u)
    )
    check("current_universe_committed_file_nonempty", ok, f"n={len(u)}")


def test_current_universe_reads_given_path_no_data_dep():
    # Reads an arbitrary flat file OUTSIDE data/ -> proves no data/ dependency.
    d = tempfile.mkdtemp()
    p = os.path.join(d, "u.json")
    with open(p, "w") as f:
        json.dump({"as_of": "2026-06-30", "tiers": [1, 2], "tickers": ["ZZZ", "AAA", "AAA"]}, f)
    u = current_universe(path=p)
    ok = u == ["AAA", "ZZZ"]  # sorted + deduped
    # a missing file -> [] (logged), never raises
    ok &= current_universe(path=os.path.join(d, "nope.json")) == []
    check("current_universe_reads_given_path_no_data_dep", ok, f"u={u}")


def test_dry_run_build_produces_nonempty_basket():
    # The committed universe + synthetic fundamentals over a subset -> a non-empty
    # basket (the empty-universe blocker would have yielded []).
    names = current_universe()[:30]
    funds = {}
    secs = {}
    for i, tk in enumerate(names):
        gp = 0.4 * i / (len(names) - 1)  # GP spread 0..0.4
        funds[tk] = {
            "total_revenue": 1000.0,
            "cost_of_revenue": 1000.0 - gp * 1000.0,
            "total_assets": 1000.0,
        }
        secs[tk] = "Tech"
    sigs = run_gp_strategy(funds, secs, capital_usd=100_000.0, max_names_per_leg=25, universe=names)
    ok = (
        len(sigs) > 0
        and any(s["side"] == "long" for s in sigs)
        and any(s["side"] == "short" for s in sigs)
    )
    check("dry_run_build_produces_nonempty_basket", ok, f"n_signals={len(sigs)}")


def test_gp_orders_are_dollar_neutral_via_rebalance():
    # The ACTUAL orders (not just the display) must be dollar-neutral: short-leg names
    # -> SELL, long-leg -> BUY, and the whole book nets ~$0. Flat starting book.
    import connectors.order_builder as ob
    from connectors.order_builder import rebalance_orders

    ft, st = _universe("Tech", 20)
    fe, se = _universe("Energy", 20)
    funds, secs = {**ft, **fe}, {**st, **se}
    sigs = run_gp_strategy(funds, secs, 100_000.0, max_names_per_leg=4)

    class _FlatBroker:
        def get_positions(self):
            return []

    orig = ob.get_last_price
    ob.get_last_price = lambda t: 100.0
    try:
        orders = rebalance_orders(sigs, _FlatBroker())
    finally:
        ob.get_last_price = orig

    long_names = {s["ticker"] for s in sigs if s["side"] == "long"}
    short_names = {s["ticker"] for s in sigs if s["side"] == "short"}
    long_ok = all(o["side"] == "buy" for o in orders if o["ticker"] in long_names)
    short_ok = all(o["side"] == "sell" for o in orders if o["ticker"] in short_names)
    # signed dollar exposure (buy +, sell -) at $100/share
    net_dollar = sum((o["qty"] if o["side"] == "buy" else -o["qty"]) for o in orders) * 100.0
    short_dollar = sum(-o["qty"] for o in orders if o["ticker"] in short_names) * 100.0
    ok = long_ok and short_ok and abs(net_dollar) < 100.0 and short_dollar < 0
    check(
        "gp_orders_are_dollar_neutral_via_rebalance",
        ok,
        f"net=${net_dollar:.0f} short=${short_dollar:.0f}",
    )


# ── Persistent sector cache (fixes the recurring rate-limit -> empty-book bug) ──
class _SectorMD:
    """Fake market-data service: returns {'sector': ...} from a mapping; records calls;
    optionally raises on any live lookup (to prove none happen when cached)."""

    def __init__(self, mapping=None, raise_on_call=False):
        self.mapping = mapping or {}
        self.calls = []
        self.raise_on_call = raise_on_call

    def get_fundamentals(self, ticker):
        self.calls.append(ticker)
        if self.raise_on_call:
            raise AssertionError(f"unexpected LIVE sector fetch for {ticker}")
        s = self.mapping.get(ticker)
        return {"sector": s} if s else {}


def _tmp():
    return os.path.join(tempfile.mkdtemp(), "live_gp_sectors.json")


def test_cached_sectors_need_no_live_fetch():
    uni = [f"T{i:02d}" for i in range(20)]
    path = _tmp()
    with open(path, "w") as f:
        json.dump({t: "Information Technology" for t in uni}, f)  # fresh cache covers all
    md = _SectorMD(raise_on_call=True)  # any live call -> AssertionError
    out = load_live_sectors(md, uni, path, max_age_days=90, seed={})
    ok = all(out[t] == "Information Technology" for t in uni) and md.calls == []
    check("cached_sectors_need_no_live_fetch", ok, f"calls={len(md.calls)}")


def test_seed_from_universe_file_needs_no_fetch():
    uni = [f"T{i:02d}" for i in range(20)]
    seed = {t: "Energy" for t in uni}
    md = _SectorMD(raise_on_call=True)
    out = load_live_sectors(md, uni, _tmp(), max_age_days=90, seed=seed)
    ok = all(out[t] == "Energy" for t in uni) and md.calls == []
    check("seed_from_universe_file_needs_no_fetch", ok, f"calls={len(md.calls)}")


def test_sector_cache_persists_across_restart():
    uni = [f"T{i:02d}" for i in range(20)]
    path = _tmp()
    md1 = _SectorMD({t: "Tech" for t in uni})  # first run fetches all, writes cache
    out1 = load_live_sectors(md1, uni, path, max_age_days=90)
    ok = len(md1.calls) == len(uni) and all(out1[t] == "Tech" for t in uni)
    # "restart": a fresh call with a provider that REFUSES to fetch must resolve from disk
    md2 = _SectorMD(raise_on_call=True)
    out2 = load_live_sectors(md2, uni, path, max_age_days=90)
    ok &= md2.calls == [] and all(out2[t] == "Tech" for t in uni)
    check("sector_cache_persists_across_restart", ok, f"c1={len(md1.calls)} c2={len(md2.calls)}")


def test_missing_sector_names_dropped_not_whole_book():
    # 10 names get a sector, 2 do not -> the 2 are dropped, the book is NON-empty.
    funds, _ = _universe("Tech", 12)
    uni = sorted(funds)
    resolvable = uni[:10]
    md = _SectorMD({t: "Information Technology" for t in resolvable})  # 2 names -> None
    sectors = load_live_sectors(md, uni, _tmp(), max_age_days=90)
    dropped = [t for t in uni if sectors[t] is None]
    sigs = run_gp_strategy(funds, sectors, 100_000.0, max_names_per_leg=25, universe=uni)
    traded = {s["ticker"] for s in sigs}
    ok = (
        len(dropped) == 2 and len(sigs) > 0 and not (traded & set(dropped))
    )  # non-empty; drops excluded
    check("missing_sector_names_dropped_not_whole_book", ok, f"dropped={dropped} n={len(sigs)}")


def test_rate_limit_falls_back_to_stale_cache():
    uni = ["T00", "T01"]
    path = _tmp()
    with open(path, "w") as f:
        json.dump({"T00": "Tech"}, f)  # T00 previously cached
    # T00's live lookup returns None (rate-limited); it must fall back to the cache, not drop.
    md = _SectorMD({"T01": "Energy"})  # returns {} for T00 (no sector)
    out = load_live_sectors(md, uni, path, max_age_days=0, seed={})  # age 0 -> cache "stale"
    ok = out["T00"] == "Tech" and out["T01"] == "Energy"  # T00 kept from stale cache
    check("rate_limit_falls_back_to_stale_cache", ok, f"out={out}")


def test_current_universe_sectors_reads_embedded_map():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "u.json")
    with open(p, "w") as f:
        json.dump({"tickers": ["A", "B"], "sectors": {"A": "Tech", "B": "Energy"}}, f)
    secs = current_universe_sectors(p)
    ok = secs == {"A": "Tech", "B": "Energy"}
    # a file with NO sectors map -> {} (backward-compatible)
    p2 = os.path.join(d, "u2.json")
    with open(p2, "w") as f:
        json.dump({"tickers": ["A", "B"]}, f)
    ok &= current_universe_sectors(p2) == {}
    check("current_universe_sectors_reads_embedded_map", ok, f"secs={secs}")


if __name__ == "__main__":
    test_ranking_quintiles_and_dollar_neutral()
    test_sector_neutral_when_cap_does_not_bind()
    test_cogs_and_assets_hygiene_drop()
    test_top_k_cap_per_leg_and_dollar_neutral()
    test_cap_legs_no_cap_when_k_nonpositive()
    test_cap_is_sector_balanced_per_leg()
    test_current_universe_committed_file_nonempty()
    test_current_universe_reads_given_path_no_data_dep()
    test_dry_run_build_produces_nonempty_basket()
    test_gp_orders_are_dollar_neutral_via_rebalance()
    test_cached_sectors_need_no_live_fetch()
    test_seed_from_universe_file_needs_no_fetch()
    test_sector_cache_persists_across_restart()
    test_missing_sector_names_dropped_not_whole_book()
    test_rate_limit_falls_back_to_stale_cache()
    test_current_universe_sectors_reads_embedded_map()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} gp-live checks passed")
    sys.exit(0 if passed == len(results) else 1)
