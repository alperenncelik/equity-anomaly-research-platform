"""
test_ml_scorer.py — the pure-numpy scorer reproduces the exported model exactly.

The whole point of the model card is that the live box scores WITHOUT sklearn and
gets the same number sklearn would. This asserts parity to 1e-6, plus the
defensive paths: no card / malformed / wrong schema / wrong strategy → None.
scikit-learn is needed only to TRAIN the reference card, so the suite skips when
it's absent.
"""

import json
import os
import sys
import tempfile

import numpy as np
import pytest

pytest.importorskip("sklearn")

from ml.dataset import build_matrix  # noqa: E402
from ml.meta_label import _build_pipeline, export_logistic_card  # noqa: E402
from ml.scorer import (  # noqa: E402
    ScorerRegistry,
    from_card,
    get_scorers,
    load_scorer,
    reset_scorers,
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _separable(n=120, seed=0):
    rng = np.random.default_rng(seed)
    obs = []
    for i in range(1, n + 1):
        win = i % 2 == 0
        z = (2.5 if win else -0.5) + float(rng.normal(0, 0.3))
        day = i
        obs.append(
            {
                "obs_id": f"p{i}",
                "strategy": "pairs",
                "status": "closed",
                "label": "win" if win else "loss",
                "opened_at": f"2026-{1 + day // 28:02d}-{1 + day % 28:02d}T15:30:00+00:00",
                "closed_at": f"2026-{1 + day // 28:02d}-{1 + (day % 28) + 1:02d}T21:00:00+00:00",
                "realized_return_pct": 0.01 if win else -0.01,
                "features": {
                    "size_usd": 1000.0,
                    "vix": 18.0,
                    "yield_curve_spread": 0.2,
                    "growth": 0.1,
                    "macro_confidence": 0.6,
                    "regime": "risk_on",
                    "side": "long",
                    "z_score": z,
                    "half_life": 5.0,
                    "hedge_ratio": 1.1,
                    "pairs_confidence": 0.7,
                },
            }
        )
    return obs


def _row_to_features(ds, i):
    """Reconstruct a feature dict from row i (NaN → missing key, as the live system
    would present an unavailable feature)."""
    return {
        name: (None if np.isnan(ds.X[i, j]) else float(ds.X[i, j]))
        for j, name in enumerate(ds.feature_names)
    }


def test_scorer_matches_sklearn_to_1e6():
    ds = build_matrix(_separable(120), "pairs")
    card = export_logistic_card(ds, min_train_obs=60)
    scorer = from_card(card)
    pipe = _build_pipeline("logistic")
    pipe.fit(ds.X, ds.y)
    ref = pipe.predict_proba(ds.X)[:, 1]
    worst = 0.0
    for i in range(0, ds.n, 7):
        got = scorer.score(_row_to_features(ds, i))
        worst = max(worst, abs(got - float(ref[i])))
    check("scorer_matches_sklearn_to_1e6", worst < 1e-6, f"max abs diff={worst:.2e}")


def test_card_roundtrips_through_json_file():
    ds = build_matrix(_separable(120, seed=2), "pairs")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "pairs.json")
        export_logistic_card(ds, path=path, min_train_obs=60)
        scorer = load_scorer(path)
        on_disk = json.load(open(path))
        ok = scorer is not None and scorer.strategy == "pairs"
        ok &= 0.0 <= scorer.score(_row_to_features(ds, 0)) <= 1.0
        ok &= on_disk["model"] == "logistic" and on_disk["schema"] == 1
    check("card_roundtrips_through_json_file", ok, f"strategy={scorer.strategy}")


def test_missing_and_malformed_cards_return_none():
    ok = load_scorer("/no/such/card.json") is None
    ok &= from_card({"schema": 1}) is None  # missing keys
    ok &= (
        from_card(
            {
                "schema": 1,
                "strategy": "x",
                "model": "logistic",
                "feature_names": ["a"],
                "impute_median": [0.0],
                "scaler_mean": [0.0],
                "scaler_scale": [1.0],
                "coef": [0.0, 0.0],  # wrong length
                "intercept": 0.0,
                "feature_schema_version": 1,
            }
        )
        is None
    )
    check("missing_and_malformed_cards_return_none", ok)


def test_wrong_schema_version_refused():
    ds = build_matrix(_separable(120, seed=3), "pairs")
    card = export_logistic_card(ds, min_train_obs=60)
    card["feature_schema_version"] = 999
    check(
        "wrong_schema_version_refused",
        from_card(card) is None,
        "feature_schema mismatch → no scorer",
    )


def test_registry_is_strategy_scoped():
    ds = build_matrix(_separable(120, seed=4), "pairs")
    with tempfile.TemporaryDirectory() as d:
        export_logistic_card(ds, path=os.path.join(d, "pairs.json"), min_train_obs=60)
        reg = ScorerRegistry(d)
        pairs_score = reg.score("pairs", _row_to_features(ds, 0))
        pead_score = reg.score("pead", {"earnings_surprise_pct": 0.3})  # no pead card
        ok = isinstance(pairs_score, float) and pead_score is None
    check("registry_is_strategy_scoped", ok, f"pairs={pairs_score} pead={pead_score}")


def test_export_guard_insufficient_data():
    ds = build_matrix(_separable(20), "pairs")
    card = export_logistic_card(ds, min_train_obs=60)
    reset_scorers()  # smoke: singleton resets cleanly
    ok = card is None and get_scorers() is not None
    check("export_guard_insufficient_data", ok, f"card={card}")


if __name__ == "__main__":
    test_scorer_matches_sklearn_to_1e6()
    test_card_roundtrips_through_json_file()
    test_missing_and_malformed_cards_return_none()
    test_wrong_schema_version_refused()
    test_registry_is_strategy_scoped()
    test_export_guard_insufficient_data()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} scorer checks passed")
    sys.exit(0 if passed == len(results) else 1)
