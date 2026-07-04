"""test_peadbt_short.py — OFFLINE tests for the short-side PEAD constructions,
network-free with synthetic curves.

Covers the pure logic (peadbt/shortbook.py):
  (a) gross_side_notional — gross $ of a side live per date;
  (b) apply_borrow_haircut — flat daily borrow drag on short notional (0 bps = no-op);
  (c) per_dollar_returns — leg P&L normalized by prior-day gross (0 when flat);
  (d) dollar_neutral_equity — $½/$½ combine; a pure short beta + drag → the drag shows,
      and borrow reduces the curve;
  (e) build_short_only end-to-end on a tiny fake WF result: the SPY hedge removes the
      market from a pure-beta short book, and the borrow haircut lowers the headline.

No network anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from peadbt.shortbook import (
    apply_borrow_haircut,
    build_short_only,
    dollar_neutral_equity,
    gross_side_notional,
    per_dollar_returns,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── (a) gross notional ────────────────────────────────────────────────────────


def test_gross_side_notional():
    trips = [
        {
            "side": "short",
            "entry_date": "2023-01-02",
            "exit_date": "2023-01-04",
            "entry_notional": 1000.0,
        },
        {
            "side": "short",
            "entry_date": "2023-01-03",
            "exit_date": "2023-01-05",
            "entry_notional": 500.0,
        },
        {
            "side": "long",
            "entry_date": "2023-01-03",
            "exit_date": "2023-01-05",
            "entry_notional": 999.0,
        },
    ]
    dates = ["2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05", "2023-01-06"]
    g = gross_side_notional(dates, trips, "short")
    check("gross short per date", g == [1000.0, 1500.0, 1500.0, 500.0, 0.0], str(g))


# ── (b) borrow haircut ────────────────────────────────────────────────────────


def test_borrow_haircut():
    dates = ["d0", "d1", "d2"]
    eq = [100_000.0, 100_000.0, 100_000.0]  # flat book
    gs = [252_000.0, 252_000.0, 252_000.0]  # short notional
    out = apply_borrow_haircut(dates, eq, gs, borrow_bps=100.0)  # 1%/yr
    # daily borrow = 252000 * (100/1e4)/252 = 252000*0.01/252 = 10.0 per day, 2 steps
    check("borrow drag applied", abs(out[-1] - (100_000.0 - 20.0)) < 1e-9, str(out))
    check("0 bps is a no-op", apply_borrow_haircut(dates, eq, gs, 0.0) == eq)


# ── (c) per-dollar returns ────────────────────────────────────────────────────


def test_per_dollar_returns():
    dates = ["d0", "d1", "d2"]
    eq = [100_000.0, 100_100.0, 100_100.0]  # +100 then flat
    gross = [10_000.0, 10_000.0, 10_000.0]
    pd = per_dollar_returns(dates, eq, gross)
    check("first is 0", pd[0] == 0.0)
    check("pnl/gross_prev", abs(pd[1] - 0.01) < 1e-12, str(pd))  # 100/10000
    check("flat step 0", pd[2] == 0.0)
    # zero gross → 0 (no fabrication / no div-by-zero)
    check("zero gross safe", per_dollar_returns(dates, eq, [0.0, 0.0, 0.0])[1] == 0.0)


# ── (d) dollar-neutral ────────────────────────────────────────────────────────


def test_dollar_neutral_combines_and_borrow_drags():
    dates = ["d0", "d1", "d2"]
    cap = 100_000.0
    # long leg per-dollar +1%/step, short leg per-dollar +0.5%/step
    long_eq = [cap, cap * 1.01, cap * 1.01 * 1.01]
    long_g = [cap, cap, cap]
    short_eq = [cap, cap * 1.005, cap * 1.005 * 1.005]
    short_g = [cap, cap, cap]
    dn = dollar_neutral_equity(dates, long_eq, long_g, short_eq, short_g, cap, borrow_bps=0.0)
    # step return ≈ 0.5*1% + 0.5*0.5% = 0.75%
    check("dn mid of legs", abs((dn[1] / cap - 1.0) - 0.0075) < 1e-6, str(dn))
    dn_b = dollar_neutral_equity(dates, long_eq, long_g, short_eq, short_g, cap, borrow_bps=200.0)
    check("borrow lowers dn", dn_b[-1] < dn[-1], f"{dn_b[-1]} vs {dn[-1]}")


# ── (e) short-only build: hedge removes beta, borrow lowers headline ──────────


@dataclass
class _Fold:
    short_dates: list = field(default_factory=list)
    short_equity_net: list = field(default_factory=list)
    short_round_trips: list = field(default_factory=list)


@dataclass
class _Res:
    folds: list = field(default_factory=list)


def test_build_short_only_hedge_and_borrow():
    dates = ["d0", "d1", "d2", "d3"]
    cap = 100_000.0
    spy = {"d0": 100.0, "d1": 101.0, "d2": 102.0, "d3": 103.0}
    # A PURE-BETA short book: net short $10k; shorting a name that tracks SPY loses as SPY
    # rises → book P&L = +exposure·spy_ret where exposure=-10k (so it LOSES on the up move).
    exp = -10_000.0
    book = [cap]
    for i in range(1, 4):
        d_prev, d_cur = dates[i - 1], dates[i]
        book.append(book[-1] + exp * (spy[d_cur] / spy[d_prev] - 1.0))
    trips = [{"side": "short", "entry_date": "d0", "exit_date": "d3", "entry_notional": 10_000.0}]
    res = _Res(folds=[_Fold(dates, book, trips)])

    def spy_close(d):
        return spy[d]

    def spy_returns(ds):
        return [(spy[ds[i]] / spy[ds[i - 1]] - 1.0) for i in range(1, len(ds))]

    out = build_short_only(res, spy_close, spy_returns, cap, borrow_bps=0.0, max_dd=0.25)
    mn = out["market_neutral"]
    # book actually lost money to the market (short in a rising market)
    check("short book is market-exposed", out["gross_of_borrow_market_exposed"]["net_return"] < 0)
    # the SPY hedge neutralizes it → market-neutral final ≈ flat (no borrow)
    check("hedge flattens the beta", abs(mn["final_equity"] - cap) < 1e-6, str(mn["final_equity"]))
    # add borrow → headline drops below flat
    out_b = build_short_only(res, spy_close, spy_returns, cap, borrow_bps=500.0, max_dd=0.25)
    check(
        "borrow lowers headline",
        out_b["market_neutral"]["final_equity"] < cap,
        str(out_b["market_neutral"]["final_equity"]),
    )
    check("verdict present", "go" in out["verdict"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
