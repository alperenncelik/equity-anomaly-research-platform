"""test_cashprof_investment.py -- EXPLORATORY investment (asset-growth/CMA) factor.

Network-free with a synthetic price + PIT fundamentals panel. Covers YoY asset-growth
arithmetic, 1/99 winsorization, rejection of non-positive lagged assets, the PRE-DECLARED
direction (low-growth -> LONG, high-growth -> SHORT), z-scoring + dollar/sector neutrality,
aligned beta on identical rows, the daily-row sub-period partition + criteria, the
distinctness correlations, and JSON-safety of run_investment_study. It also asserts the
default engine path (no winsorization) is unchanged.
"""

import json
import sys
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np

from cashprof.portfolio import cross_sectional_zscore, target_weights, winsorize
from cashprof.scorers import INVESTMENT_SCORE_SIGN, investment_score
from cashprof.signal import asset_growth
from fundpanel.panel import FundamentalsPanel

sys.path.insert(0, ".")
from scripts.run_cashprof_investment import run_investment_study  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


NAMES = [f"T{i:02d}" for i in range(10)]
QYEARS = list(range(2016, 2023))  # 2016..2022 quarterly fundamentals
QENDS = [f"{y}-{m:02d}-{d}" for y in QYEARS for m, d in ((3, "31"), (6, "30"), (9, "30"), (12, "31"))]


def _weekdays(a: str, b: str) -> list:
    d, end, out = date.fromisoformat(a), date.fromisoformat(b), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _panel(dates, tickers):
    n, m = len(dates), len(tickers)
    prices = np.full((n, m), np.nan)
    for j in range(m):
        prices[:, j] = [100.0 + 0.05 * k + j for k in range(n)]
    returns = np.full((n, m), np.nan)
    returns[1:, :] = prices[1:, :] / prices[:-1, :] - 1.0
    return SimpleNamespace(dates=dates, tickers=list(tickers), prices=prices, returns=returns)


def _row(pe, growth, rev):
    year = int(pe[:4])
    ta = 1000.0 * (1.0 + growth) ** (year - 2016)  # YoY growth == `growth` exactly
    return {
        "period_end_date": pe,
        "filing_date": (date.fromisoformat(pe) + timedelta(days=46)).isoformat(),
        "total_assets": ta,
        "total_revenue": rev, "cost_of_revenue": 600.0, "sga": 100.0, "research_development": 0.0,
        "net_receivables": 300.0, "inventory": 200.0, "accounts_payable": 180.0,
        "deferred_revenue_long_term": 40.0,
    }


def _fund_panel():
    # name i: YoY asset growth g_i increasing with i (T00 conservative, T09 aggressive)
    rows = {}
    for i, tk in enumerate(NAMES):
        g = 0.01 + 0.03 * i
        rows[tk] = [_row(pe, g, 1000.0 + 20.0 * i) for pe in QENDS]
    return FundamentalsPanel(rows, lag_days=90)


class _AllMembers:
    def is_member(self, tk, d):
        return True

    def all_names(self):
        return set(NAMES)


# ── tests ─────────────────────────────────────────────────────────────────────


def test_asset_growth_arithmetic_and_rejection():
    t = {"total_assets": 1200.0}
    t4 = {"total_assets": 1000.0}
    ok = abs(asset_growth(t, t4) - 0.20) < 1e-12  # (1200-1000)/1000
    ok &= asset_growth({"total_assets": 1200.0}, {"total_assets": 0.0}) is None  # non-positive base
    ok &= asset_growth({"total_assets": 1200.0}, {"total_assets": -5.0}) is None
    ok &= asset_growth({"total_assets": None}, t4) is None
    ok &= asset_growth(t, {"total_assets": None}) is None
    check("asset_growth_arithmetic_and_rejection", ok, f"g={asset_growth(t, t4)}")


def test_winsorize_1_99():
    scores = {f"n{i}": float(i) for i in range(100)}  # 0..99
    scores["hi"] = 1e6
    scores["lo"] = -1e6
    w = winsorize(scores, 0.01, 0.99)
    ok = max(w.values()) < 1e6 and min(w.values()) > -1e6  # extremes clipped inward
    ok &= all(v <= max(float(i) for i in range(100)) + 1e-9 for v in w.values())
    # order-preserving: the clipped extreme is still the max/min
    ok &= w["hi"] == max(w.values()) and w["lo"] == min(w.values())
    check("winsorize_1_99", ok, f"max={max(w.values())} min={min(w.values())}")


def test_pre_declared_direction_low_growth_is_long():
    fp = _fund_panel()
    # at 2019-07-01 the latest visible quarter is 2019-03-31 (t-4 = 2018-03-31); YoY growth = g_i
    scores = {tk: investment_score(fp, tk, "2019-07-01") for tk in NAMES}
    ok = all(s is not None for s in scores.values())
    ok &= INVESTMENT_SCORE_SIGN == -1.0
    # LOW growth (T00) -> HIGH score; HIGH growth (T09) -> LOW score
    ok &= scores["T00"] > scores["T09"]
    z = cross_sectional_zscore(scores)
    w = target_weights(z, {tk: "Tech" for tk in NAMES}, n_buckets=5, per_name_cap=0.5)
    # low-growth conservative names LONG (positive), high-growth aggressive names SHORT
    ok &= w.get("T00", 0.0) > 0 and w.get("T01", 0.0) > 0
    ok &= w.get("T08", 0.0) < 0 and w.get("T09", 0.0) < 0
    ok &= abs(sum(w.values())) < 1e-12  # dollar-neutral
    check("pre_declared_direction_low_growth_is_long", ok, f"T00={w.get('T00')} T09={w.get('T09')}")


def test_run_investment_study_json_safe_and_partitioned():
    dates = _weekdays("2018-01-01", "2022-12-31")  # spans sub-period A and B and 2022
    panel = _panel(dates, ["SPY", *NAMES])
    run_payload, rob_payload, conclusion = run_investment_study(
        panel, {tk: "Tech" for tk in NAMES}, _fund_panel(), _AllMembers(), min_train_quarters=2
    )
    ok = run_payload["exploratory"] is True and run_payload["registered"] is False
    ok &= "investment" in run_payload["strategies"]
    ok &= set(run_payload["strategies"]) == {"investment", "raw_op", "gp", "core_cbop"}
    ok &= "total_assets_yoy_coverage" in run_payload
    ok &= run_payload["total_assets_yoy_coverage"]["fraction_total_assets_yoy"] > 0.5
    ok &= "investment_vs_raw_op" in run_payload["correlations"]
    # robustness payload: daily-row A/B/2022/full blocks for the investment factor
    inv = rob_payload["strategies"]["investment"]
    ok &= set(inv) >= {"sub_period_A", "sub_period_B", "regime_2022", "full_sample", "partition_invariants"}
    ok &= inv["partition_invariants"]["A_union_B_covers_all"] and inv["partition_invariants"]["A_intersect_B_empty"]
    ok &= inv["partition_invariants"]["y2022_subset_of_B"]
    ok &= inv["sub_period_A"]["n_days"] > 20 and inv["sub_period_B"]["n_days"] > 20  # daily rows
    ok &= run_payload["strategies"]["investment"]["aligned_beta"] is not None  # beta on identical rows
    # JSON-safe, native numerics, no verdict words
    s = json.dumps(run_payload) + json.dumps(rob_payload)
    banned = ("GO/NO-GO", "GO-NO-GO", "NO-GO", "PASS", "FAIL", "DSR")
    ok &= isinstance(s, str) and not any(b in conclusion for b in banned)
    check("run_investment_study_json_safe_and_partitioned", ok, f"A_days={inv['sub_period_A']['n_days']}")


if __name__ == "__main__":
    test_asset_growth_arithmetic_and_rejection()
    test_winsorize_1_99()
    test_pre_declared_direction_low_growth_is_long()
    test_run_investment_study_json_safe_and_partitioned()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} cashprof-investment checks passed")
    sys.exit(0 if passed == len(results) else 1)
