"""test_pead_market_adjusted.py — OFFLINE tests for the PEAD market-adjusted
diagnostics, network-free with synthetic prices.

Covers:
  (a) pure aggregators — bucket_by_spy_sign, monthly_split, car_aggregate (incl.
      None beta-adj excluded), and trailing_beta (stock = 2·SPY → beta 2);
  (b) market REMOVAL end-to-end — a stock that grows at exactly SPY's rate has a
      big RAW signed drift but ~ZERO market-adjusted CAR (it was all beta); a stock
      that grows FASTER keeps a positive market-adjusted CAR (real idiosyncratic drift);
  (c) down-market split — a long name that rises on SPY-DOWN days shows a POSITIVE
      book return in the SPY-down bucket.

Prices are fully controlled by the fake; the diagnostic logic under test is the real
peadbt.market_adjusted code. No network anywhere.
"""

from __future__ import annotations

from datetime import date

from backtest.engine import business_days
from peadbt.events import EarningsEvent
from peadbt.market_adjusted import (
    MarketAdjustedAnalysis,
    bucket_by_spy_sign,
    car_aggregate,
    monthly_split,
    trailing_beta,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


class _FakePrices:
    """Point-in-time provider over {ticker: [close per business-day index]}.
    get_closes_asof returns trailing closes on/before end_date (no look-ahead)."""

    def __init__(self, dates: list[date], series: dict[str, list[float]]) -> None:
        self.dates = dates
        self.series = series

    def get_closes_asof(self, ticker: str, end_date, lookback_days: int = 60) -> list[float]:
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
        s = self.series.get(ticker)
        if s is None:
            return []
        j = None
        for i, d in enumerate(self.dates):
            if d <= end:
                j = i
            else:
                break
        if j is None:
            return []
        lo = max(0, j - lookback_days + 1)
        return [float(x) for x in s[lo : j + 1]]


def _long_event(ticker: str, rd: date) -> EarningsEvent:
    return EarningsEvent(
        ticker,
        rd,
        before_market=True,
        timing_known=True,
        actual_eps=1.10,
        consensus_eps=1.00,
        surprise=0.10,
    )


# ── (a) pure aggregators ──────────────────────────────────────────────────────


def test_bucket_by_spy_sign():
    book = [0.01, 0.02, -0.01, 0.03]
    spy = [0.01, -0.02, -0.01, 0.005]
    b = bucket_by_spy_sign(book, spy)
    check("up bucket mean", abs(b["spy_up_days"]["mean"] - 0.02) < 1e-12, str(b["spy_up_days"]))
    check(
        "down bucket mean", abs(b["spy_down_days"]["mean"] - 0.005) < 1e-12, str(b["spy_down_days"])
    )
    check("up n", b["spy_up_days"]["n"] == 2)
    check("down n", b["spy_down_days"]["n"] == 2)
    check("all hit-rate", abs(b["all"]["hit_rate"] - 0.75) < 1e-12, str(b["all"]))


def test_monthly_split():
    dts = ["2023-01-05", "2023-01-20", "2023-02-10"]
    book = [0.01, 0.02, -0.03]
    spy = [0.02, -0.05, 0.01]
    m = monthly_split(dts, book, spy)
    check("two months", m["n_months"] == 2, str(m["n_months"]))
    neg, pos = m["spy_negative_months"], m["spy_positive_months"]
    # Jan: spy (1.02*0.95-1)<0 → negative; book (1.01*1.02-1)=0.0302
    check("neg month n", neg["n"] == 1 and pos["n"] == 1, f"{neg} {pos}")
    check("neg month book", abs(neg["mean"] - (1.01 * 1.02 - 1)) < 1e-9, str(neg))
    check("pos month book", abs(pos["mean"] - (-0.03)) < 1e-12, str(pos))


def test_car_aggregate_none_excluded():
    rows = [
        {
            "hold": 10,
            "direction": "long",
            "signed_raw": 0.05,
            "signed_madj": 0.03,
            "signed_betaadj": 0.02,
        },
        {
            "hold": 10,
            "direction": "long",
            "signed_raw": 0.07,
            "signed_madj": 0.05,
            "signed_betaadj": None,
        },
        {
            "hold": 10,
            "direction": "short",
            "signed_raw": -0.01,
            "signed_madj": 0.01,
            "signed_betaadj": 0.0,
        },
    ]
    agg = car_aggregate(rows)
    long10 = agg["by_hold"][10]["long"]
    check("long n_events", long10["n_events"] == 2)
    check(
        "long mkt-adj mean",
        abs(long10["market_adj"]["mean"] - 0.04) < 1e-12,
        str(long10["market_adj"]),
    )
    check("beta-adj None excluded", long10["beta_adj"]["n"] == 1, str(long10["beta_adj"]))
    check("long %pos", long10["market_adj"]["pct_pos"] == 1.0)
    check("all group n", agg["by_hold"][10]["all"]["n_events"] == 3)


def test_trailing_beta():
    spy = [
        0.01,
        -0.02,
        0.015,
        -0.01,
        0.02,
        -0.005,
        0.03,
        -0.015,
        0.008,
        -0.02,
        0.012,
        -0.018,
        0.02,
        -0.01,
        0.005,
        -0.02,
        0.03,
        -0.006,
        0.01,
        -0.02,
        0.015,
        -0.01,
    ]
    stock = [2.0 * x for x in spy]
    b = trailing_beta(stock, spy)
    check("beta ~ 2", b is not None and abs(b - 2.0) < 1e-9, str(b))
    check("beta None below min_obs", trailing_beta([0.01, 0.02], [0.01, 0.02]) is None)


# ── (b) market removal end-to-end ─────────────────────────────────────────────


def _growth(base: float, rate: float, n: int) -> list[float]:
    return [base * (rate**i) for i in range(n)]


def test_pure_beta_has_zero_market_adjusted_car():
    dates = business_days("2023-01-02", "2023-04-30")
    n = len(dates)
    spy = _growth(100.0, 1.01, n)  # SPY compounds +1%/day
    mkt = _growth(50.0, 1.01, n)  # stock grows at EXACTLY SPY's rate → pure beta
    md = _FakePrices(dates, {"SPY": spy, "MKT": mkt})
    a = MarketAdjustedAnalysis(md, [_long_event("MKT", dates[0])], dates, car_holds=(5, 10))
    res = a.run()
    g = res["car"]["by_hold"][5]["long"]
    raw = g["raw"]["mean"]
    madj = g["market_adj"]["mean"]
    check("raw looks like edge", raw > 0.02, f"raw={raw}")  # +5% over 5 days
    check("market-adj ~ 0 (all beta)", abs(madj) < 1e-9, f"madj={madj}")


def test_real_drift_survives_market_removal():
    dates = business_days("2023-01-02", "2023-04-30")
    n = len(dates)
    spy = _growth(100.0, 1.01, n)  # +1%/day
    drift = _growth(50.0, 1.02, n)  # stock grows FASTER than SPY → real idiosyncratic drift
    md = _FakePrices(dates, {"SPY": spy, "DRIFT": drift})
    a = MarketAdjustedAnalysis(md, [_long_event("DRIFT", dates[0])], dates, car_holds=(5, 10))
    res = a.run()
    g = res["car"]["by_hold"][10]["long"]
    raw = g["raw"]["mean"]
    madj = g["market_adj"]["mean"]
    check("market-adj stays positive", madj > 0.02, f"madj={madj}")
    check("market-adj below raw (some was market)", madj < raw, f"madj={madj} raw={raw}")


# ── (c) down-market split ─────────────────────────────────────────────────────


def test_book_positive_on_spy_down_days():
    # 6 business days. SPY has down days (idx 1 and 3); a LONG name rises every day.
    dates = business_days("2023-01-02", "2023-01-09")  # 6 weekdays
    spy = [100.0, 99.0, 101.0, 98.0, 102.0, 100.0]
    up = [50.0, 51.0, 52.0, 53.0, 54.0, 55.0]  # long name, up every day
    md = _FakePrices(dates, {"SPY": spy, "UP": up})
    a = MarketAdjustedAnalysis(md, [_long_event("UP", dates[0])], dates, book_hold=5)
    res = a.run()
    down = res["down_market"]["daily"]["spy_down_days"]
    check("has SPY-down days", down["n"] >= 1, str(down))
    check("book POSITIVE on SPY-down days", down["mean"] > 0, str(down))
    check("book hit-rate 100% on down days", abs(down["hit_rate"] - 1.0) < 1e-12, str(down))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
