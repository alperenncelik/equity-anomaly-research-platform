"""
test_ml_meta_label.py — meta-labeling trainer: guards + honest OOS eval.

Network-free. scikit-learn is a dev/offline dep; if it's absent the suite skips
this module rather than failing. Asserts the trainer NEVER fabricates a model on
too little or single-class data, produces out-of-sample metrics on learnable
data, and only marks a model 'ok' when its OOS precision clears the bar.
"""

import sys

import numpy as np
import pytest

pytest.importorskip("sklearn")  # offline-only dependency

from ml.dataset import build_matrix  # noqa: E402
from ml.meta_label import train_meta_model  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _obs(i, label, z):
    return {
        "obs_id": f"p{i}",
        "strategy": "pairs",
        "status": "closed",
        "label": label,
        "opened_at": "2026-01-01T00:00:00+00:00",  # overwritten below via index spacing
        "closed_at": "2026-01-01T00:00:00+00:00",
        "realized_return_pct": 0.01 if label == "win" else -0.01,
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


def _separable(n=120, seed=0):
    """n pairs obs over consecutive days; z_score separates win from loss."""
    rng = np.random.default_rng(seed)
    obs = []
    for i in range(1, n + 1):
        win = i % 2 == 0
        z = (2.5 if win else -0.5) + float(rng.normal(0, 0.3))
        o = _obs(i, "win" if win else "loss", z)
        day = 1 + (i - 1)
        o["opened_at"] = f"2026-{1 + day // 28:02d}-{1 + day % 28:02d}T15:30:00+00:00"
        o["closed_at"] = f"2026-{1 + day // 28:02d}-{1 + (day % 28) + 1:02d}T21:00:00+00:00"
        obs.append(o)
    return obs


def test_insufficient_data_guard():
    ds = build_matrix([_obs(i, "win" if i % 2 else "loss", 1.0) for i in range(1, 11)], "pairs")
    res = train_meta_model(ds, min_train_obs=60)
    ok = res.status == "insufficient_data" and res.model is None and res.n == 10
    check("insufficient_data_guard", ok, f"status={res.status} n={res.n}")


def test_single_class_guard():
    ds = build_matrix([_obs(i, "win", 2.0) for i in range(1, 81)], "pairs")
    res = train_meta_model(ds, min_train_obs=60)
    ok = res.status == "single_class" and res.model is None
    check("single_class_guard", ok, f"status={res.status}")


def test_learnable_data_trains_and_scores():
    ds = build_matrix(_separable(120), "pairs")
    res = train_meta_model(
        ds, model="gradient_boosting", n_splits=4, min_train_obs=60, min_precision=0.55
    )
    ok = res.status == "ok" and res.model is not None and bool(res.metrics)
    ok = ok and res.metrics["n_oos"] > 0 and res.metrics["precision"] >= 0.55
    # final model can score new rows
    proba = res.model.predict_proba(ds.X[:5])[:, 1]
    ok = ok and proba.shape == (5,) and bool(np.all((proba >= 0) & (proba <= 1)))
    check(
        "learnable_data_trains_and_scores",
        bool(ok),
        f"status={res.status} prec={res.metrics.get('precision'):.3f} auc={res.metrics.get('auc')}",
    )


def test_oos_excludes_seed_block_no_leak():
    ds = build_matrix(_separable(100, seed=1), "pairs")
    res = train_meta_model(ds, n_splits=4, min_train_obs=60)
    # OOS predictions never cover the whole sample (the seed block is never tested)
    ok = 0 < res.oof_index.shape[0] < ds.n and res.oof_index.max() < ds.n
    ok &= len(set(res.oof_index.tolist())) == res.oof_index.shape[0]  # no dup
    check("oos_excludes_seed_block_no_leak", bool(ok), f"oos={res.oof_index.shape[0]}/{ds.n}")


if __name__ == "__main__":
    test_insufficient_data_guard()
    test_single_class_guard()
    test_learnable_data_trains_and_scores()
    test_oos_excludes_seed_block_no_leak()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} meta-label checks passed")
    sys.exit(0 if passed == len(results) else 1)
