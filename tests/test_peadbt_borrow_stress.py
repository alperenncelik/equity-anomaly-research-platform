"""test_peadbt_borrow_stress.py — OFFLINE tests for the borrow/capacity stress logic,
network-free with synthetic curves. No real borrow data anywhere (none exists).

Covers (peadbt/borrow_stress.py):
  (a) percentile — interpolated;
  (b) make_tiered_rate_fn — |surprise| buckets map to the disclosed bps schedule;
  (c) weighted_borrow_series — per-trade rate weights the daily borrow $;
  (d) apply_daily_haircut — subtracts the precomputed borrow;
  (e) _crossing / flat_sweep — a monotone-decaying net Sharpe crosses 0.3 at the right
      interpolated bps, on a tiny fake WF result;
  (f) market_neutral_short — a pure-beta short book is hedged flat; borrow lowers it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from peadbt.borrow_stress import (
    _crossing,
    apply_daily_haircut,
    flat_rate,
    flat_sweep,
    make_tiered_rate_fn,
    market_neutral_short,
    percentile,
    weighted_borrow_series,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── (a) percentile ────────────────────────────────────────────────────────────


def test_percentile():
    check("median", abs(percentile([1, 2, 3, 4, 5], 50) - 3.0) < 1e-9)
    check(
        "p75 interp",
        abs(percentile([0, 1, 2, 3], 75) - 2.25) < 1e-9,
        str(percentile([0, 1, 2, 3], 75)),
    )
    check("empty None", percentile([], 50) is None)


# ── (b) tiered rate ───────────────────────────────────────────────────────────


def test_tiered_rate_fn():
    # population |surprise| 0.01..0.10; pctiles 50/75/90 → thresholds ~0.055/0.0775/0.091
    pop = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10]
    fn = make_tiered_rate_fn(pop, pctiles=(50.0, 75.0, 90.0), tier_bps=(50, 150, 300, 500))
    check("small surprise → cheapest", fn({"surprise": -0.01}) == 50)
    check("mid surprise → tier2", fn({"surprise": -0.06}) == 150)
    check("large → tier3", fn({"surprise": -0.08}) == 300)
    check("extreme → most expensive", fn({"surprise": -0.10}) == 500)


# ── (c,d) weighted borrow + haircut ───────────────────────────────────────────


def test_weighted_borrow_and_haircut():
    dates = ["d0", "d1", "d2"]
    trips = [
        {
            "side": "short",
            "entry_date": "d0",
            "exit_date": "d2",
            "entry_notional": 100_000.0,
            "surprise": -0.2,
        },
        {
            "side": "short",
            "entry_date": "d0",
            "exit_date": "d2",
            "entry_notional": 50_000.0,
            "surprise": -0.02,
        },
    ]

    # trade1 at 500 bps, trade2 at 100 bps
    def rate(t):
        return 500.0 if abs(t["surprise"]) >= 0.1 else 100.0

    b = weighted_borrow_series(dates, trips, rate)
    # daily = 100000*(500/1e4)/252 + 50000*(100/1e4)/252 = 19.841 + 1.984 = 21.825
    check(
        "weighted daily borrow",
        abs(b[0] - (100_000 * 0.05 / 252 + 50_000 * 0.01 / 252)) < 1e-6,
        str(b[0]),
    )
    eq = [100_000.0, 100_000.0, 100_000.0]
    out = apply_daily_haircut(dates, eq, b)  # 2 steps of borrow[i-1]
    check("haircut subtracts 2 days", abs(out[-1] - (100_000.0 - 2 * b[0])) < 1e-6, str(out))


# ── (e) crossing / breakeven ──────────────────────────────────────────────────


def test_crossing():
    rows = [
        {"bps": 0.0, "net_sharpe": 1.0},
        {"bps": 100.0, "net_sharpe": 0.5},
        {"bps": 200.0, "net_sharpe": 0.1},
    ]
    # 0.3 lies between bps 100 (0.5) and 200 (0.1): frac=(0.5-0.3)/(0.5-0.1)=0.5 → 150
    check(
        "breakeven interp",
        abs(_crossing(rows, "net_sharpe", 0.3) - 150.0) < 1e-9,
        str(_crossing(rows, "net_sharpe", 0.3)),
    )
    check("never crosses → None", _crossing(rows, "net_sharpe", 2.0) is None)


# ── (f) market-neutral short with borrow, on a fake WF result ─────────────────


@dataclass
class _Fold:
    short_dates: list = field(default_factory=list)
    short_equity_net: list = field(default_factory=list)
    short_round_trips: list = field(default_factory=list)


@dataclass
class _Res:
    folds: list = field(default_factory=list)


def _fake_res():
    dates = ["d0", "d1", "d2", "d3"]
    cap = 100_000.0
    spy = {"d0": 100.0, "d1": 101.0, "d2": 102.0, "d3": 103.0}
    exp = -10_000.0  # net short
    book = [cap]
    for i in range(1, 4):
        book.append(book[-1] + exp * (spy[dates[i]] / spy[dates[i - 1]] - 1.0))  # pure beta
    trips = [
        {
            "side": "short",
            "entry_date": "d0",
            "exit_date": "d3",
            "entry_notional": 10_000.0,
            "surprise": -0.2,
        }
    ]
    return _Res([_Fold(dates, book, trips)]), spy, cap


def test_market_neutral_short_hedge_and_borrow():
    res, spy, cap = _fake_res()

    def spy_close(d):
        return spy[d]

    def spy_returns(ds):
        return [(spy[ds[i]] / spy[ds[i - 1]] - 1.0) for i in range(1, len(ds))]

    s0, v0, n0, eq0 = market_neutral_short(res, spy_close, spy_returns, cap, flat_rate(0.0), 0.25)
    check("hedge flattens pure beta", abs(eq0[-1] - cap) < 1e-6, str(eq0[-1]))
    check("n trades", n0 == 1)
    s1, v1, n1, eq1 = market_neutral_short(res, spy_close, spy_returns, cap, flat_rate(500.0), 0.25)
    check("borrow lowers headline", eq1[-1] < eq0[-1], f"{eq1[-1]} vs {eq0[-1]}")

    sweep = flat_sweep(res, spy_close, spy_returns, cap, 0.25, levels=(0.0, 100.0, 500.0))
    check("sweep has all levels", len(sweep["levels"]) == 3)
    check("breakeven keys present", "net_sharpe_0.3" in sweep["breakeven"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
