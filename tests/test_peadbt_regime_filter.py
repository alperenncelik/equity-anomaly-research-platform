"""test_peadbt_regime_filter.py — OFFLINE tests for the risk-off regime filter,
network-free with synthetic prices/returns.

Covers (peadbt/regime_filter.py):
  (a) spy_below_ma_state — below vs above an N-day MA; insufficient history → None;
  (b) active_mask — stand down on 'below', governed by the PRIOR day (no look-ahead);
  (c) switch_cost_series — cost only on transition days, scaled by turned-over notional;
  (d) apply_filter / masked / active_only — flat-day zeroing + switch drag, and the
      activity-normalized subset;
  (e) activity_stats — fractions of days and of entries removed;
  (f) summarize — metrics on a return series.
"""

from __future__ import annotations

from peadbt.regime_filter import (
    active_mask,
    active_only,
    activity_stats,
    apply_filter,
    masked,
    spy_below_ma_state,
    summarize,
    switch_cost_series,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── (a) below-MA state ────────────────────────────────────────────────────────


def test_spy_below_ma_state():
    # a rising then falling SPY path
    series = [100.0 + i for i in range(30)] + [130.0 - 3.0 * i for i in range(1, 12)]
    dates = [f"D{i:03d}" for i in range(len(series))]
    idx = {d: i for i, d in enumerate(dates)}

    def asof(d, n):
        j = idx[d]
        return series[max(0, j - n + 1) : j + 1]

    st = spy_below_ma_state(dates, asof, ma_window=10)
    check("early → None (short history)", st["D003"] is None, str(st["D003"]))
    check("rising → above", st["D029"] == "above", str(st["D029"]))
    check("falling → below", st[dates[-1]] == "below", str(st[dates[-1]]))


# ── (b) active mask, prior-day governed ───────────────────────────────────────


def test_active_mask_no_lookahead():
    dates = ["d0", "d1", "d2", "d3"]
    state = {"d0": "above", "d1": "below", "d2": "above", "d3": "above"}
    a = active_mask(dates, state)
    check("d0 uses own state (above→active)", a["d0"] is True)
    check("d1 uses d0 (above→active)", a["d1"] is True)
    check("d2 uses d1 (below→FLAT)", a["d2"] is False, "prior-day governs, no look-ahead")
    check("d3 uses d2 (above→active)", a["d3"] is True)
    check("unknown → active", active_mask(["x"], {"x": None})["x"] is True)


# ── (c) switch costs ──────────────────────────────────────────────────────────


def test_switch_cost_series():
    dates = ["d0", "d1", "d2"]
    active = {"d0": True, "d1": False, "d2": True}  # switch at d1 (down) and d2 (up)
    gross = [10_000.0, 8_000.0, 6_000.0]
    nexp = [-10_000.0, -8_000.0, -6_000.0]
    cap = 100_000.0
    sc = switch_cost_series(dates, active, gross, nexp, slippage_bps=5.0, capital=cap)
    check("no cost on d0", sc[0] == 0.0)
    # d1 = stand-down → unwind YESTERDAY's book (index 0): (10000+10000)*5bps/1e4/cap
    check("d1 unwind cost", abs(sc[1] - (20_000.0 * 5 / 1e4 / cap)) < 1e-12, str(sc[1]))
    # d2 = re-enter → establish TODAY's book (index 2): (6000+6000)*5bps
    check("d2 enter cost", abs(sc[2] - (12_000.0 * 5 / 1e4 / cap)) < 1e-12, str(sc[2]))


# ── (d) apply_filter / masked / active_only ───────────────────────────────────


def test_apply_filter_and_masks():
    dates = ["d0", "d1", "d2"]
    active = {"d0": True, "d1": False, "d2": True}
    rets = [0.01, 0.02, -0.01]
    sc = [0.0, 0.001, 0.0005]
    f = apply_filter(rets, dates, active, sc)
    check("active day keeps ret − cost", abs(f[0] - 0.01) < 1e-12)
    check("flat day = 0 − cost", abs(f[1] - (-0.001)) < 1e-12, str(f[1]))
    check("re-enter keeps ret − cost", abs(f[2] - (-0.0105)) < 1e-12, str(f[2]))
    m = masked(rets, dates, active)
    check("masked zeros flat day, no cost", m == [0.01, 0.0, -0.01], str(m))
    ao = active_only(rets, dates, active)
    check("active-only drops flat day", ao == [0.01, -0.01], str(ao))


# ── (e) activity stats ────────────────────────────────────────────────────────


def test_activity_stats():
    dates = ["2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"]
    active = {"2023-01-02": True, "2023-01-03": False, "2023-01-04": False, "2023-01-05": True}
    trips = [
        {"entry_date": "2023-01-02"},  # active → kept
        {"entry_date": "2023-01-03"},  # flat → removed
        {"entry_date": "2023-01-04"},  # flat → removed
    ]
    a = activity_stats(dates, active, trips)
    check("half the days removed", abs(a["frac_days_removed"] - 0.5) < 1e-12, str(a))
    check("2/3 entries removed", abs(a["frac_entries_removed"] - 2 / 3) < 1e-12, str(a))
    check("2 switches", a["n_switches"] == 2, str(a))


# ── (f) summarize ─────────────────────────────────────────────────────────────


def test_summarize():
    dates = [f"2023-0{m}-15" for m in (1, 2, 3)]
    rets = [0.01, -0.02, 0.03]
    s = summarize(rets, dates)
    check("n_days", s["n_days"] == 3)
    check(
        "total return compounded",
        abs(s["total_return"] - ((1.01 * 0.98 * 1.03) - 1)) < 1e-9,
        str(s["total_return"]),
    )
    check("mean daily", abs(s["mean_daily"] - (0.02 / 3)) < 1e-9)
    check("empty → None", summarize([], [])["net_sharpe"] is None)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} checks passed")
