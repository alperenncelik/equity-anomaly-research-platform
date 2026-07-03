"""test_panel_validation.py -- OFFLINE known-answer tests for the panel-validation layer.
Covers the four checks (positive, off-median underflow incl. the KBL-type case, off-median
spike, split-aware jump), clean-name pass, all-NaN pass, and build_panel integration
(excluded, not silently repaired). Network-free.
"""

from __future__ import annotations

import numpy as np

from statarb.data_panel import build_panel
from statarb.panel_validation import validate_columns


def test_validate_columns_known_answers():
    tickers = ["GOOD", "ZERO", "KBLU", "SPIKE", "JUMP", "EMPTY"]
    cols = {
        "GOOD": [100.0, 101.0, 100.0, 102.0, 101.0],  # clean -> kept
        "ZERO": [100.0, 0.0, 100.0, 100.0, 100.0],  # non-positive -> excluded
        "KBLU": [200.0, 0.001, 200.0, 200.0, 200.0],  # underflow off median -> excluded (KBL-type)
        "SPIKE": [100.0, 20000.0, 100.0, 100.0, 100.0],  # > 100x median -> excluded
        "JUMP": [100.0, 10.0, 200.0, 100.0, 100.0],  # 10->200 = 20x > split scale -> excluded
        "EMPTY": [np.nan] * 5,  # all-NaN -> kept here (build_panel owns no-history drop)
    }
    prices = np.column_stack([cols[t] for t in tickers])
    keep, viol = validate_columns(prices, tickers)
    kept = {tickers[i] for i in keep}
    excluded = {v["ticker"] for v in viol}
    assert kept == {"GOOD", "EMPTY"}
    assert excluded == {"ZERO", "KBLU", "SPIKE", "JUMP"}
    reasons = {v["ticker"]: v["reason"] for v in viol}
    assert "non-positive" in reasons["ZERO"]
    assert "underflow" in reasons["KBLU"]
    assert "spike" in reasons["SPIKE"]
    assert "jump" in reasons["JUMP"]


def test_clean_split_only_style_series_not_excluded():
    # a legit name ranging 10x over its life (e.g. $20 -> $200) is NOT flagged
    prices = np.array([[20.0], [40.0], [80.0], [150.0], [200.0]])
    keep, viol = validate_columns(prices, ["GROWTH"])
    assert keep == [0] and viol == []


def test_build_panel_excludes_kbl_type_not_repaired():
    class FakeMD:
        def get_closes_asof(self, tk, end, n):
            return {
                "OK": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0],
                "KBL": [200.0, 0.001, 205.0, 200.0, 210.0, 0.002],  # underflow corruption
            }[tk]

    p = build_panel(
        FakeMD(), ["OK", "KBL"], "2020-01-06", "2020-01-10", lookback_days=1, buffer_days=0
    )
    assert "KBL" not in p.tickers  # EXCLUDED, not kept-with-NaN'd-prints
    assert "OK" in p.tickers
    assert any(v["ticker"] == "KBL" for v in p.excluded_invalid)  # reported
    assert not np.isinf(p.returns).any()
