"""test_panel_validation.py -- OFFLINE known-answer tests for the FROZEN panel-validation layer.
Covers the structural checks (positive, split-aware jump) and the off-median RAW cross
-consistency rule: AEL (non-positive) and ACOR (absurd adjustment factor) are EXCLUDED, AMC
(off-median but raw-corroborated) SURVIVES as extreme_but_consistent, KBL (jump) is EXCLUDED.
Network-free.
"""

from __future__ import annotations

import numpy as np

from statarb.data_panel import build_panel
from statarb.panel_validation import validate_columns


def _offmed_smooth(high: float, low: float, n_high: int = 30, n_decline: int = 15) -> list[float]:
    """A plateau at `high` then a SMOOTH geometric decline to `low` -- off the median (min < 1%
    of median when high dominates) but with NO > 15x day-over-day step (so it does not trip the
    jump guard). Models the AMC/ACOR shape: inflated median from early prices, real low tail."""
    return [high] * n_high + list(np.geomspace(high, low, n_decline))


def test_structural_checks_no_raw():
    tickers = ["GOOD", "ZERO", "JUMP", "OFFMED", "EMPTY"]
    cols = {
        "GOOD": [100.0, 101.0, 100.0, 102.0, 101.0],  # clean -> kept
        "ZERO": [100.0, 0.0, 100.0, 100.0, 100.0],  # non-positive -> excluded
        "JUMP": [100.0, 10.0, 200.0, 100.0, 100.0],  # 10->200 = 20x -> excluded (jump)
        "OFFMED": _offmed_smooth(200.0, 1.0)[:5],  # too short to be off-median here -> kept
        "EMPTY": [np.nan] * 5,  # all-NaN -> kept (build_panel owns no-history drop)
    }
    prices = np.column_stack([np.array(cols[t], float) for t in tickers])
    keep, excluded, extreme = validate_columns(prices, tickers)
    kept = {tickers[i] for i in keep}
    assert {"GOOD", "EMPTY"} <= kept
    excl = {v["ticker"]: v["reason"] for v in excluded}
    assert "non-positive" in excl["ZERO"]
    assert "jump" in excl["JUMP"]
    assert extreme == []


def test_offmedian_without_raw_is_excluded_candidate():
    adj = np.array(_offmed_smooth(200.0, 1.15), float).reshape(-1, 1)  # median 200, min 1.15 < 2.0
    keep, excluded, extreme = validate_columns(adj, ["CAND"])  # no raw provided
    assert keep == [] and extreme == []
    assert excluded and "off-median" in excluded[0]["reason"] and "no raw" in excluded[0]["reason"]


def test_cross_consistency_amc_survives_acor_excluded():
    tickers = ["AMC", "ACOR", "RAWOFF"]
    adj = {
        "AMC": _offmed_smooth(200.0, 1.15),  # inflated median 200, real low tail 1.15
        "ACOR": _offmed_smooth(2778.0, 26.0),  # min 26 < 1% of 2778 -> off-median
        "RAWOFF": _offmed_smooth(200.0, 0.5),  # raw ALSO underflows here
    }
    raw = {
        "AMC": _offmed_smooth(15.0, 1.15),  # raw median 15 -> factor 200/15=13x (ok); 1.15 not off
        "ACOR": _offmed_smooth(23.0, 26.0),  # raw median 23 -> factor 2778/23=120x (ABSURD)
        "RAWOFF": _offmed_smooth(200.0, 0.5),  # raw min 0.5 < 1% of 200 -> raw off-median
    }
    P = np.column_stack([np.array(adj[t], float) for t in tickers])
    R = np.column_stack([np.array(raw[t], float) for t in tickers])
    keep, excluded, extreme = validate_columns(P, tickers, R)
    kept = {tickers[i] for i in keep}
    excl = {v["ticker"] for v in excluded}
    ext = {v["ticker"] for v in extreme}
    assert "AMC" in kept and "AMC" in ext  # off-median but raw-corroborated -> SURVIVES
    assert "ACOR" in excl  # absurd adjustment factor -> EXCLUDED
    assert "RAWOFF" in excl  # raw also off-median -> EXCLUDED


def test_build_panel_cross_consistency_wiring():
    amc_adj = _offmed_smooth(200.0, 1.15)  # off-median (no jump)
    amc_raw = _offmed_smooth(15.0, 1.15)  # raw corroborates -> keep
    n = len(amc_adj)
    closes = {
        "OK": [100.0 + i * 0.1 for i in range(n)],
        "AMC": amc_adj,
        "KBL": [200.0] * (n - 1) + [0.001],  # jump -> excluded before any raw fetch
    }

    class FakeMD:
        def get_closes_asof(self, tk, end, k):
            return closes[tk]

        def get_bars_asof(self, tk, end, k):  # raw close, only fetched for off-median candidates
            return [{"close": c} for c in (amc_raw if tk == "AMC" else [])]

    p = build_panel(
        FakeMD(), ["OK", "AMC", "KBL"], "2020-01-02", "2020-04-01", lookback_days=1, buffer_days=0
    )
    assert "AMC" in p.tickers  # off-median but raw-corroborated -> KEPT
    assert any(v["ticker"] == "AMC" for v in p.extreme_but_consistent)  # reported as such
    assert "KBL" not in p.tickers  # jump -> excluded
    assert not np.isinf(p.returns).any()
