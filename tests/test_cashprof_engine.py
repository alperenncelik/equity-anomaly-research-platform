"""test_cashprof_engine.py -- EXPLORATORY CbOP phase-2 engine/portfolio/folds/runner.

Network-free with an injected synthetic price panel + PIT fundamentals panel. Covers the
expanding quarterly fold geometry, z-scoring, dollar/sector neutrality, quintile assignment,
PIT (t, t-4) selection, aligned beta on identical rows, turnover + costs, identical folds
across strategies, core-CbOP-vs-Raw-OP distinctness on a constructed panel, coverage/zero-
fill/filing diagnostics, and JSON-safe native output from run_study.
"""

import json
import sys
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np

from cashprof.diagnostics import run_diagnostics
from cashprof.engine import CbOPBacktester, _aligned_beta
from cashprof.folds import build_quarterly_folds, quarterly_rebalance_rows
from cashprof.portfolio import cross_sectional_zscore, target_weights
from cashprof.scorers import core_cbop_score, gp_score, raw_op_score, t_and_prior
from fundpanel.panel import FundamentalsPanel

sys.path.insert(0, ".")
from scripts.run_cashprof import run_study  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── synthetic data ────────────────────────────────────────────────────────────

TECH = [f"T{i:02d}" for i in range(10)]
QENDS = [
    "2013-03-31", "2013-06-30", "2013-09-30", "2013-12-31",
    "2014-03-31", "2014-06-30", "2014-09-30", "2014-12-31",
    "2015-03-31", "2015-06-30",
]


def _weekdays(start_iso: str, end_iso: str) -> list:
    d, end = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    out = []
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


def _filing(pe_iso: str, proxy: bool = False) -> str | None:
    return None if proxy else (date.fromisoformat(pe_iso) + timedelta(days=46)).isoformat()


def _row(pe, *, rev=1000.0, cogs=600.0, sga=100.0, rnd=0.0, ar=300.0, inv=200.0,
         ap=180.0, deflt=40.0, assets=5000.0, proxy=False):
    return {
        "period_end_date": pe, "filing_date": _filing(pe, proxy),
        "total_revenue": rev, "cost_of_revenue": cogs, "sga": sga, "research_development": rnd,
        "net_receivables": ar, "inventory": inv, "accounts_payable": ap,
        "deferred_revenue_long_term": deflt, "total_assets": assets,
    }


def _fund_panel(rev_of=lambda i: 1000.0 + 50.0 * i):
    """A FundamentalsPanel over the Tech names; OP (hence core CbOP == OP here, no accrual
    change quarter-to-quarter) increases with name index so quintiles are deterministic."""
    rows_by_ticker = {}
    for i, tk in enumerate(TECH):
        rows_by_ticker[tk] = [_row(pe, rev=rev_of(i)) for pe in QENDS]
    return FundamentalsPanel(rows_by_ticker, lag_days=90)


class _AllMembers:
    def is_member(self, tk, d):
        return True

    def all_names(self):
        return set(TECH)


# ── tests ─────────────────────────────────────────────────────────────────────


def test_quarterly_folds_geometry():
    dates = _weekdays("2015-01-01", "2015-12-31")
    rb = quarterly_rebalance_rows(dates, "2015-01-01")
    _, folds = build_quarterly_folds(dates, "2015-01-01", min_train_quarters=2)
    ok = len(rb) == 4  # 4 calendar quarters in 2015
    ok &= len(folds) == 2  # min 2 training quarters -> Q3, Q4 are test quarters
    ok &= folds[0]["train_quarters"] == 2 and folds[1]["train_quarters"] == 3  # expanding
    # no train/test overlap; contiguous test windows
    ok &= folds[0]["test_end"] < folds[1]["test_start"]
    ok &= folds[0]["train_end"] < folds[0]["test_start"]
    ok &= all(f["test_obs"] > 0 and f["train_obs"] > 0 for f in folds)
    check("quarterly_folds_geometry", ok, f"rb={len(rb)} folds={len(folds)}")


def test_zscore_and_neutrality():
    z = cross_sectional_zscore({"A": 1.0, "B": 2.0, "C": 3.0})
    ok = abs(z["B"]) < 1e-12 and z["A"] < 0 < z["C"]  # mean-centered
    ok &= abs(cross_sectional_zscore({"A": 5.0, "B": 5.0})["A"]) < 1e-12  # degenerate -> 0
    scores = {tk: float(i) for i, tk in enumerate(TECH)}
    secs = {tk: "Tech" for tk in TECH}
    w = target_weights(scores, secs, n_buckets=5, per_name_cap=0.5)  # cap not binding here
    ok &= abs(sum(w.values())) < 1e-12  # dollar-neutral
    ok &= sum(1 for v in w.values() if v > 0) == 2 and sum(1 for v in w.values() if v < 0) == 2
    ok &= {"T08", "T09"} == {tk for tk, v in w.items() if v > 0}  # top quintile long
    ok &= {"T00", "T01"} == {tk for tk, v in w.items() if v < 0}  # bottom quintile short
    ok &= abs(sum(v for v in w.values() if v > 0) - 0.5) < 1e-12  # leg gross = 0.5
    # sector-neutral: two disjoint sectors each form their own quintiles
    two_sec = {**{tk: "A" for tk in TECH[:6]}, **{tk: "B" for tk in TECH[6:]}}
    w2 = target_weights(scores, two_sec, n_buckets=2, per_name_cap=0.5, min_sector_names=2)
    ok &= abs(sum(w2.values())) < 1e-12 and len(w2) > 0  # still dollar-neutral per book
    check("zscore_and_neutrality", ok, f"w={w}")


def test_scorers_pit_yoy_and_missing_core():
    fp = _fund_panel()
    # at 2015-07-01, latest visible quarter is 2015-03-31 (2015-06-30 filed ~Aug, not visible)
    row_t, row_t4 = t_and_prior(fp, "T05", "2015-07-01")
    ok = row_t is not None and row_t["period_end_date"] == "2015-03-31"
    ok &= row_t4 is not None and row_t4["period_end_date"] == "2014-03-31"  # ~1yr prior
    ok &= core_cbop_score(fp, "T05", "2015-07-01") is not None
    ok &= gp_score(fp, "T05", "2015-07-01") is not None  # frozen import works
    # a name whose latest visible quarter drops a core component -> core CbOP None
    bad = FundamentalsPanel(
        {"X": [_row(pe, ar=None if pe == "2015-03-31" else 300.0) for pe in QENDS]}, lag_days=90
    )
    ok &= core_cbop_score(bad, "X", "2015-07-01") is None  # missing receivables -> not computable
    check("scorers_pit_yoy_and_missing_core", ok, f"t={row_t and row_t['period_end_date']}")


def test_aligned_beta_identical_rows():
    # book = 1.5*market on identical rows -> beta ~ 1.5
    m = list(np.linspace(-0.02, 0.02, 60))
    b = [1.5 * x for x in m]
    beta = _aligned_beta(b, m)
    ok = beta is not None and abs(beta - 1.5) < 1e-6
    # engine market_return must be aligned to the same rows as daily_net_return (same length)
    dates = _weekdays("2015-01-01", "2015-12-31")
    panel = _panel(dates, ["SPY", *TECH])
    eng = CbOPBacktester(panel, {tk: "Tech" for tk in TECH}, _fund_panel(), core_cbop_score,
                         membership=_AllMembers(), min_train_quarters=2)
    res = eng.run()
    ok &= len(res.market_return) == len(res.daily_net_return) == len(res.dates)
    ok &= res.summary["aligned_beta"] is not None
    check("aligned_beta_identical_rows", ok, f"beta={beta}")


def test_engine_runs_costs_turnover_folds():
    dates = _weekdays("2015-01-01", "2015-12-31")
    panel = _panel(dates, ["SPY", *TECH])
    eng = CbOPBacktester(panel, {tk: "Tech" for tk in TECH}, _fund_panel(), core_cbop_score,
                         membership=_AllMembers(), min_train_quarters=2)
    res = eng.run()
    ok = res.summary["n_folds"] == 2 and len(res.turnover) == 2  # one rebalance per test quarter
    ok &= all(f["n_long"] == 2 and f["n_short"] == 2 for f in res.folds)  # quintile counts
    ok &= all(f["n_eligible"] == 10 for f in res.folds)
    ok &= res.equity_net[-1] < res.equity_gross[-1]  # costs make NET < GROSS
    ok &= res.summary["annualized_turnover"] is not None
    check("engine_runs_costs_turnover_folds", ok, f"summary={res.summary['n_folds']}")


def test_identical_folds_across_strategies():
    dates = _weekdays("2015-01-01", "2015-12-31")
    panel = _panel(dates, ["SPY", *TECH])
    fp, secs, mem = _fund_panel(), {tk: "Tech" for tk in TECH}, _AllMembers()
    starts = {}
    for name, fn in (("core", core_cbop_score), ("op", raw_op_score), ("gp", gp_score)):
        res = CbOPBacktester(panel, secs, fp, fn, membership=mem, min_train_quarters=2).run()
        starts[name] = [f["test_start"] for f in res.folds]
    ok = starts["core"] == starts["op"] == starts["gp"] and len(starts["core"]) == 2
    check("identical_folds_across_strategies", ok, f"starts={starts['core']}")


def test_core_cbop_distinct_from_raw_op_signal():
    # Construct rows where the accrual adjustment REVERSES the OP ordering: a name with high
    # OP but a large receivables BUILD (dAR>0) gets a low core-CbOP, and vice versa.
    def rows(rev, ar_t, ar_t4):
        r = [_row(pe, rev=rev, ar=ar_t4) for pe in QENDS]
        r[-2] = _row("2015-03-31", rev=rev, ar=ar_t)  # the t row used at 2015-07-01
        return r

    fp = FundamentalsPanel(
        {
            "HI_OP": rows(2000.0, ar_t=900.0, ar_t4=100.0),   # high OP, huge dAR -> low CbOP
            "LO_OP": rows(700.0, ar_t=100.0, ar_t4=900.0),    # low OP, negative dAR -> high CbOP
        },
        lag_days=90,
    )
    op_hi = raw_op_score(fp, "HI_OP", "2015-07-01")
    op_lo = raw_op_score(fp, "LO_OP", "2015-07-01")
    cb_hi = core_cbop_score(fp, "HI_OP", "2015-07-01")
    cb_lo = core_cbop_score(fp, "LO_OP", "2015-07-01")
    ok = op_hi > op_lo and cb_hi < cb_lo  # ranking REVERSED by the accrual adjustment
    check("core_cbop_distinct_from_raw_op_signal", ok, f"op=({op_hi:.3f},{op_lo:.3f}) cb=({cb_hi:.3f},{cb_lo:.3f})")


def test_diagnostics_zero_fill_and_filing():
    # T00: full + real filing; T01: SG&A missing (zero-filled) + proxy filing.
    fp = FundamentalsPanel(
        {
            "T00": [_row(pe) for pe in QENDS],
            "T01": [_row(pe, sga=None, proxy=True) for pe in QENDS],
        },
        lag_days=90,
    )
    diag = run_diagnostics(fp, _AllMembers(), ["T00", "T01"], ["2015-07-01"])
    ok = diag["n_rows"] == 2
    ok &= diag["op_computable_fraction"] == 1.0
    ok &= abs(diag["zero_fill_rates"]["sga_zero_fill_rate"] - 0.5) < 1e-12  # 1 of 2 zero-filled
    ok &= diag["filing_date_diagnostics"]["real_filing_rows"] == 1
    ok &= diag["filing_date_diagnostics"]["proxy_lag_rows"] == 1
    ok &= abs(diag["core_cbop_computable_fraction"] - 1.0) < 1e-12
    check("diagnostics_zero_fill_and_filing", ok, f"diag={diag['zero_fill_rates']}")


def test_run_study_json_safe():
    dates = _weekdays("2015-01-01", "2015-12-31")
    panel = _panel(dates, ["SPY", *TECH])
    payload, conclusion = run_study(
        panel, {tk: "Tech" for tk in TECH}, _fund_panel(), _AllMembers(), min_train_quarters=2
    )
    ok = payload["exploratory"] is True and payload["registered"] is False
    ok &= payload["identical_folds_across_strategies"] is True
    ok &= set(payload["strategies"]) == {"core_cbop", "secondary_cbop", "raw_op", "gp"}
    ok &= "core_cbop_vs_raw_op" in payload["correlations"]
    ok &= "coverage_diagnostics" in payload and "conclusion" in payload
    # JSON-safe with NO custom NumPy handling (default= not allowed)
    s = json.dumps(payload)
    ok &= isinstance(s, str) and "GO" not in conclusion.replace("GO/NO-GO", "")
    check("run_study_json_safe", ok, f"folds={payload['n_folds']}")


if __name__ == "__main__":
    test_quarterly_folds_geometry()
    test_zscore_and_neutrality()
    test_scorers_pit_yoy_and_missing_core()
    test_aligned_beta_identical_rows()
    test_engine_runs_costs_turnover_folds()
    test_identical_folds_across_strategies()
    test_core_cbop_distinct_from_raw_op_signal()
    test_diagnostics_zero_fill_and_filing()
    test_run_study_json_safe()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} cashprof-engine checks passed")
    sys.exit(0 if passed == len(results) else 1)
