"""
test_ml_dataset.py — closed observations → trainable matrix (PURE, no sklearn).

Asserts: deterministic columns, NaN preserved for unavailable features (never 0),
only closed+labeled rows included, flats dropped, win/loss → 1/0, time ordering,
pairs vs pead separation, and a round-trip through an in-memory TradeJournal.
"""

import math
import sys

import numpy as np

from analytics.trade_journal import TradeJournal
from ml.dataset import build_matrix, feature_names, load_datasets

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _pairs_obs(i, label, status="closed", z=2.0, rev_growth=0.1):
    return {
        "obs_id": f"p{i}",
        "strategy": "pairs",
        "status": status,
        "label": label,
        "opened_at": f"2026-01-{i:02d}T15:30:00+00:00",
        "closed_at": f"2026-01-{i + 2:02d}T21:00:00+00:00",
        "realized_return_pct": 0.01 if label == "win" else -0.01,
        "features": {
            "size_usd": 1000.0,
            "vix": 18.0,
            "yield_curve_spread": 0.2,
            "growth": rev_growth,
            "macro_confidence": 0.6,
            "regime": "risk_on",
            "side": "long",
            "z_score": z,
            "half_life": 5.0,
            "hedge_ratio": 1.1,
            "pairs_confidence": 0.7,
        },
    }


def _pead_obs(i, label, sentiment=None):
    return {
        "obs_id": f"e{i}",
        "strategy": "pead",
        "status": "closed",
        "label": label,
        "opened_at": f"2026-02-{i:02d}T15:30:00+00:00",
        "closed_at": f"2026-02-{i + 1:02d}T21:00:00+00:00",
        "realized_return_pct": 0.02 if label == "win" else -0.02,
        "features": {
            "size_usd": 800.0,
            "vix": 19.0,
            "yield_curve_spread": 0.1,
            "growth": 0.0,
            "macro_confidence": 0.5,
            "regime": "neutral",
            "side": "long",
            "earnings_surprise_pct": 0.3,
            "revenue_surprise_pct": None,  # unavailable → NaN
            "sentiment_score": sentiment,  # unavailable → NaN
            "pead_confidence": 0.6,
            "drift_direction": "long",
        },
    }


def test_columns_deterministic_and_shaped():
    obs = [_pairs_obs(i, "win" if i % 2 else "loss") for i in range(1, 7)]
    ds = build_matrix(obs, "pairs")
    ok = ds.feature_names == feature_names("pairs") and ds.X.shape == (6, len(ds.feature_names))
    # one-hot for regime/side present
    ok &= "regime=risk_on" in ds.feature_names and "side=long" in ds.feature_names
    check("columns_deterministic_and_shaped", ok, f"shape={ds.X.shape} d={len(ds.feature_names)}")


def test_null_features_preserved_as_nan():
    ds = build_matrix([_pead_obs(1, "win")], "pead")
    j = ds.feature_names.index("revenue_surprise_pct")
    k = ds.feature_names.index("sentiment_score")
    ok = math.isnan(ds.X[0, j]) and math.isnan(ds.X[0, k])
    # an available numeric is NOT nan
    e = ds.feature_names.index("earnings_surprise_pct")
    ok &= ds.X[0, e] == 0.3
    check(
        "null_features_preserved_as_nan", ok, f"rev={ds.X[0, j]} sent={ds.X[0, k]} eps={ds.X[0, e]}"
    )


def test_only_closed_labeled_rows_and_flats_dropped():
    obs = [
        _pairs_obs(1, "win"),
        _pairs_obs(2, "loss"),
        _pairs_obs(3, "win", status="open"),  # open → excluded
        _pairs_obs(4, "flat"),  # flat → dropped (default)
    ]
    ds = build_matrix(obs, "pairs")
    keep_flat = build_matrix(obs, "pairs", drop_flat=False)
    ok = ds.n == 2 and set(ds.y.tolist()) == {0, 1}
    ok &= keep_flat.n == 3  # flat now kept (as 0)
    check("only_closed_labeled_rows_and_flats_dropped", ok, f"n={ds.n} keep_flat_n={keep_flat.n}")


def test_rows_sorted_by_opened_at():
    obs = [_pairs_obs(5, "win"), _pairs_obs(1, "loss"), _pairs_obs(3, "win")]
    ds = build_matrix(obs, "pairs")
    ok = list(np.argsort(ds.t_open)) == list(range(ds.n))  # already ascending
    check("rows_sorted_by_opened_at", ok, f"t_open={[str(t)[:10] for t in ds.t_open]}")


def test_pairs_and_pead_separated():
    obs = [_pairs_obs(1, "win"), _pead_obs(2, "loss")]
    pairs = build_matrix(obs, "pairs")
    pead = build_matrix(obs, "pead")
    ok = pairs.n == 1 and pead.n == 1
    ok &= "drift_direction=skip" in pead.feature_names
    ok &= "z_score" in pairs.feature_names and "z_score" not in pead.feature_names
    check(
        "pairs_and_pead_separated",
        ok,
        f"pairs.d={len(pairs.feature_names)} pead.d={len(pead.feature_names)}",
    )


def test_load_datasets_roundtrip_through_journal():
    j = TradeJournal(db_path=":memory:")
    j.record_observation(
        {
            "run_date": "2026-01-01",
            "opened_at": "2026-01-01T15:30:00+00:00",
            "strategy": "pairs",
            "ticker": "NVDA-AMD",
            "pair_id": "NVDA-AMD",
            "side": "long",
            "size_usd": 1000.0,
            "regime": "risk_on",
            "features": _pairs_obs(1, "win")["features"],
        }
    )
    # close it out so it becomes a labeled training row
    j._close_observation(
        j.export_observations()[0]["obs_id"],
        entry_price=10.0,
        exit_price=11.0,
        realized_pnl=100.0,
        realized_return_pct=0.1,
        holding_days=2,
        label="win",
        exit_reason=None,
        closed_at="2026-01-03T21:00:00+00:00",
    )
    dsets = load_datasets(journal=j)
    ok = dsets["pairs"].n == 1 and dsets["pead"].n == 0 and dsets["pairs"].y[0] == 1
    check(
        "load_datasets_roundtrip_through_journal",
        ok,
        f"pairs.n={dsets['pairs'].n} pead.n={dsets['pead'].n}",
    )


if __name__ == "__main__":
    test_columns_deterministic_and_shaped()
    test_null_features_preserved_as_nan()
    test_only_closed_labeled_rows_and_flats_dropped()
    test_rows_sorted_by_opened_at()
    test_pairs_and_pead_separated()
    test_load_datasets_roundtrip_through_journal()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} dataset checks passed")
    sys.exit(0 if passed == len(results) else 1)
