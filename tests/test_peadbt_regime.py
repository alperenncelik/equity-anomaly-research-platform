"""test_peadbt_regime.py — OFFLINE tests for the regime-robustness diagnostic,
network-free with synthetic returns + a synthetic point-in-time SPY series.

Covers (peadbt/regime.py):
  (a) bucket_report — mean / Sharpe / daily-PF / maxDD / %positive-months on a known
      return series, and empty → all None;
  (b) calendar_labels — 2022 → bear, else bull;
  (c) partition — routes returns to the right bucket by per-date label;
  (d) spy_regime_labels — a rising→falling SPY series flips the 200-MA trend label, a
      volatile window is tagged high-vol, and >10% off the peak is tagged drawdown.
"""

from __future__ import annotations

from peadbt.regime import (
    _returns_profit_factor,
    bucket_report,
    calendar_labels,
    partition,
    pct_positive_months,
    spy_regime_labels,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── (a) bucket metrics ────────────────────────────────────────────────────────


def test_bucket_report():
    dates = [f"2022-01-{d:02d}" for d in range(1, 6)]
    rets = [0.01, -0.005, 0.01, -0.005, 0.01]  # +,-,+,-,+
    b = bucket_report(rets, dates)
    check("n_days", b["n_days"] == 5)
    check("mean", abs(b["mean_daily"] - 0.004) < 1e-9, str(b["mean_daily"]))
    # PF = (0.01*3) / (0.005*2) = 0.03/0.01 = 3
    check("daily PF", abs(_returns_profit_factor(rets) - 3.0) < 1e-9)
    check("has verdict", "verdict" in b and "go" in b["verdict"])
    empty = bucket_report([], [])
    check("empty → None", empty["n_days"] == 0 and empty["net_sharpe"] is None)


def test_pct_positive_months():
    dates = ["2022-01-05", "2022-01-20", "2022-02-10", "2022-03-01"]
    rets = [0.02, 0.01, -0.05, 0.03]  # Jan +, Feb -, Mar +
    pm, nm = pct_positive_months(rets, dates)
    check("3 months", nm == 3, str(nm))
    check("2/3 positive", abs(pm - 2 / 3) < 1e-9, str(pm))


# ── (b,c) calendar + partition ────────────────────────────────────────────────


def test_calendar_and_partition():
    dates = ["2022-06-01", "2023-01-01", "2024-05-05"]
    lab = calendar_labels(dates)
    check("2022 → bear", lab["2022-06-01"] == "bear_2022")
    check("2023 → bull", lab["2023-01-01"] == "bull_2023on")
    parts = partition([0.1, 0.2, 0.3], dates, lab)
    check("bear has 1", parts["bear_2022"][0] == [0.1])
    check("bull has 2", parts["bull_2023on"][0] == [0.2, 0.3])


# ── (d) SPY regime labels ─────────────────────────────────────────────────────


def test_spy_regime_labels():
    # Build a 320-point SPY path: 260 calm rising (low vol), then a VOLATILE decline
    # (big alternating swings → high realized vol + net drawdown + below the 200-MA).
    calm = [100.0 + 0.1 * i for i in range(260)]  # steadily up, low dispersion
    fall = []
    p = calm[-1]
    for k in range(60):
        p = p * (0.95 if k % 2 == 0 else 1.03)  # ±swings, net ~−1%/2 steps → deep drawdown
        fall.append(p)
    series = calm + fall
    dates = [f"D{i:04d}" for i in range(len(series))]
    idx = {d: i for i, d in enumerate(dates)}

    def asof(d, n):
        j = idx[d]
        return series[max(0, j - n + 1) : j + 1]

    # label two representative dates: one deep in the calm rally, one deep in the fall
    up_date = dates[255]
    down_date = dates[315]
    out = spy_regime_labels([up_date, down_date], asof)
    check(
        "calm rally → above 200MA",
        out["trend"][up_date] == "spy_above_200ma",
        str(out["trend"][up_date]),
    )
    check(
        "sharp fall → below 200MA",
        out["trend"][down_date] == "spy_below_200ma",
        str(out["trend"][down_date]),
    )
    check(
        "fall → drawdown (>10% off peak)",
        out["drawdown"][down_date] == "spy_drawdown",
        str(out["drawdown"][down_date]),
    )
    check("calm → not drawdown", out["drawdown"][up_date] == "spy_normal")
    # the falling window is the higher-vol one
    check("fall → high vol", out["vol"][down_date] == "high_vol", str(out["vol"][down_date]))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
