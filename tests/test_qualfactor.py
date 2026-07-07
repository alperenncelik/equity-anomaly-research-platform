"""test_qualfactor.py -- OFFLINE tests for the gross-profitability quality harness (family #12).
Network-free: synthetic fundamentals + a hand-built price Panel + a fake membership. Asserts the
PIT/no-look-ahead signal, the COGS-null data-hygiene drop, the membership gate (no post-delisting
quarters), sector- and dollar-neutral construction, and an end-to-end run with a finite honest beta.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta

import numpy as np

from fundpanel.panel import FundamentalsPanel
from qualfactor.engine import QualityBacktester
from qualfactor.portfolio import target_weights
from qualfactor.signal import gross_profitability

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _q(period_end, filing_date, rev, cogs, assets):
    return {
        "period_end_date": period_end,
        "filing_date": filing_date,
        "filing_date_missing": filing_date is None,
        "total_revenue": rev,
        "cost_of_revenue": cogs,
        "gross_profit": (rev if cogs is None else rev - cogs),  # provider fallback we must ignore
        "total_assets": assets,
        "shares_outstanding": 1000.0,
    }


# ---- data hygiene / factor value ----------------------------------------------
def test_gp_hygiene_and_value():
    ok = gross_profitability(_q("2023-03-31", "2023-05-01", 1000.0, 600.0, 5000.0)) == 0.08
    # COGS null -> dropped even though provider gross_profit is present (never trusted)
    ok &= gross_profitability(_q("2023-03-31", "2023-05-01", 1000.0, None, 5000.0)) is None
    # non-positive COGS or assets -> dropped
    ok &= gross_profitability(_q("2023-03-31", "2023-05-01", 1000.0, 0.0, 5000.0)) is None
    ok &= gross_profitability(_q("2023-03-31", "2023-05-01", 1000.0, 600.0, 0.0)) is None
    # a legitimately negative GP (revenue < COGS) is a real value, kept
    ok &= (
        gross_profitability(_q("2023-03-31", "2023-05-01", 500.0, 800.0, 3000.0))
        == (500 - 800) / 3000
    )
    check("gp_hygiene_and_value", ok, "")


# ---- portfolio: sector- and dollar-neutral, long high GP / short low GP --------
def test_target_weights_sector_and_dollar_neutral():
    # two sectors, 10 names each; GP increasing with the index within each sector.
    scores, sectors = {}, {}
    for sec in ("Tech", "Energy"):
        for i in range(10):
            tk = f"{sec[0]}{i}"
            scores[tk] = float(i)  # 0..9
            sectors[tk] = sec
    w = target_weights(scores, sectors, n_buckets=5, gross_target=1.0, per_name_cap=1.0)
    longs = {k for k, v in w.items() if v > 0}
    shorts = {k for k, v in w.items() if v < 0}
    # top quintile (i in {8,9}) long, bottom quintile (i in {0,1}) short, in EACH sector
    ok = longs == {"T8", "T9", "E8", "E9"} and shorts == {"T0", "T1", "E0", "E1"}
    ok &= abs(sum(w.values())) < 1e-12  # dollar-neutral
    ok &= abs(sum(v for v in w.values() if v > 0) - 0.5) < 1e-12  # each leg gross = 0.5
    check(
        "target_weights_sector_and_dollar_neutral",
        ok,
        f"longs={sorted(longs)} shorts={sorted(shorts)}",
    )


# ---- engine: PIT as-of signal + membership gate --------------------------------
def _panel(tickers, n=40, start=date(2020, 1, 1)):
    dates = []
    d = start
    while len(dates) < n:
        if d.weekday() < 5:
            dates.append(d)
        d += timedelta(days=1)
    prices = np.full((n, len(tickers)), np.nan, dtype=float)
    for j, _tk in enumerate(tickers):
        prices[:, j] = [100.0 + 0.1 * i + j for i in range(n)]  # gently trending, all finite
    returns = np.full((n, len(tickers)), np.nan, dtype=float)
    returns[1:, :] = prices[1:, :] / prices[:-1, :] - 1.0

    class _P:
        pass

    p = _P()
    p.dates, p.tickers, p.prices, p.returns, p.dropped = dates, list(tickers), prices, returns, []
    return p


class _FakeMembership:
    """is_member(tk, date_iso) True only within the ticker's [start,end] listing window."""

    def __init__(self, windows):
        self._w = windows  # {ticker: (start_iso, end_iso)}

    def is_member(self, tk, d):
        w = self._w.get(tk)
        return bool(w and w[0] <= d <= w[1])

    def all_names(self):
        return set(self._w)


def test_scores_pit_asof_membership_and_hygiene():
    tickers = ["SPY", "AAA", "DEAD", "NOCOGS"]
    panel = _panel(tickers)
    fund = FundamentalsPanel(
        {
            # AAA: an early quarter (GP .04) then a later one filed 2020-02-14 (GP .10)
            "AAA": [
                _q("2019-09-30", "2019-11-01", 1000.0, 800.0, 5000.0),  # GP 0.04
                _q("2019-12-31", "2020-02-14", 1200.0, 700.0, 5000.0),  # GP 0.10, knowable 02-14
            ],
            "DEAD": [_q("2019-09-30", "2019-11-01", 900.0, 500.0, 4000.0)],  # GP 0.10 but delisted
            "NOCOGS": [
                _q("2019-12-31", "2020-02-01", 1000.0, None, 5000.0)
            ],  # COGS null -> dropped
        },
        lag_days=90,
    )
    membership = _FakeMembership(
        {
            "AAA": ("2015-01-01", "2026-01-01"),
            "DEAD": ("2015-01-01", "2019-12-31"),  # delisted end-2019 -> not a member in 2020
            "NOCOGS": ("2015-01-01", "2026-01-01"),
        }
    )
    eng = QualityBacktester(
        panel, {"AAA": "Tech", "DEAD": "Tech", "NOCOGS": "Tech"}, fund, membership=membership
    )

    # find the row index for 2020-02-20 (>= the 02-14 filing) and one before it (2020-02-10)
    iso = [d.isoformat() for d in panel.dates]
    t_after = next(i for i, d in enumerate(iso) if d >= "2020-02-14")
    t_before = next(i for i, d in enumerate(iso) if d >= "2020-02-10")

    s_before = eng._scores_at(t_before)  # only the 2019-11-01 filing knowable
    s_after = eng._scores_at(t_after)  # the 2020-02-14 filing now knowable
    ok = abs(s_before.get("AAA", -1) - 0.04) < 1e-9  # PIT: earlier quarter before its later filing
    ok &= (
        abs(s_after.get("AAA", -1) - 0.10) < 1e-9
    )  # switches only after filing date (no look-ahead)
    ok &= "DEAD" not in s_after  # membership gate: delisted name excluded (no phantom quarter)
    ok &= "NOCOGS" not in s_after  # COGS-null hygiene drop
    check("scores_pit_asof_membership_and_hygiene", ok, f"before={s_before} after={s_after}")


def test_engine_runs_and_beta_is_finite():
    # 2 sectors x 6 names + SPY; all have a knowable quarter -> the book trades and marks.
    names = [f"T{i}" for i in range(6)] + [f"E{i}" for i in range(6)]
    panel = _panel(["SPY", *names], n=48)
    fund_rows = {}
    for i, tk in enumerate(names):
        fund_rows[tk] = [_q("2019-09-30", "2019-11-01", 1000.0 + 10 * i, 600.0, 5000.0)]
    fund = FundamentalsPanel(fund_rows, lag_days=90)
    sectors = {tk: ("Tech" if tk.startswith("T") else "Energy") for tk in names}
    membership = _FakeMembership({tk: ("2015-01-01", "2026-01-01") for tk in names})
    eng = QualityBacktester(panel, sectors, fund, membership=membership, per_name_cap=1.0)
    res = eng.run_rows(1, 47)
    s = res.summary
    ok = s["n_days"] == 47 and s["n_rebalances"] >= 1
    ok &= isinstance(s["aligned_beta"], float) and np.isfinite(s["aligned_beta"])
    ok &= isinstance(s["sharpe"], float)
    check("engine_runs_and_beta_is_finite", ok, f"n_days={s['n_days']} beta={s['aligned_beta']}")


if __name__ == "__main__":
    test_gp_hygiene_and_value()
    test_target_weights_sector_and_dollar_neutral()
    test_scores_pit_asof_membership_and_hygiene()
    test_engine_runs_and_beta_is_finite()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} qualfactor checks passed")
    sys.exit(0 if passed == len(results) else 1)
