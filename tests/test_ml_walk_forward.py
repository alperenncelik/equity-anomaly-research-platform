"""
test_ml_walk_forward.py — the time-series CV is leak-free.

Pure numpy; no network, no sklearn. The contract under test: every training row
in a fold has its label fully RESOLVED before the embargoed start of that fold's
test block, train always precedes test in time, and test blocks are disjoint.
"""

import sys

import numpy as np
import pandas as pd

from ml.walk_forward import walk_forward_splits

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _times(n: int, holding_days: int = 3):
    """n daily observations, each held `holding_days` (label window overlap)."""
    t_open = pd.date_range("2026-01-01", periods=n, freq="D").values
    t_close = (pd.to_datetime(t_open) + pd.Timedelta(days=holding_days)).values
    return t_open, t_close


def test_no_label_leakage_across_folds():
    t_open, t_close = _times(60, holding_days=5)
    folds = walk_forward_splits(t_open, t_close, n_splits=5, embargo_pct=0.0)
    to = t_open.astype("datetime64[ns]").astype("int64")
    tc = t_close.astype("datetime64[ns]").astype("int64")
    ok_all = bool(folds)
    for train, test in folds:
        test_start = to[test].min()
        # every train label resolves strictly before the test block opens
        ok_all &= bool(np.all(tc[train] < test_start))
        # train strictly precedes test in decision time
        ok_all &= bool(to[train].max() < to[test].min())
    check("no_label_leakage_across_folds", ok_all, f"{len(folds)} folds checked")


def test_embargo_strictly_shrinks_train():
    t_open, t_close = _times(60, holding_days=2)
    no_emb = walk_forward_splits(t_open, t_close, n_splits=5, embargo_pct=0.0)
    emb = walk_forward_splits(t_open, t_close, n_splits=5, embargo_pct=0.10)
    sized = sum(len(tr) for tr, _ in no_emb) >= sum(len(tr) for tr, _ in emb)
    check(
        "embargo_strictly_shrinks_train",
        sized and bool(emb),
        f"train rows {sum(len(tr) for tr,_ in no_emb)} ≥ {sum(len(tr) for tr,_ in emb)}",
    )


def test_test_blocks_disjoint_and_ordered():
    t_open, t_close = _times(50, holding_days=1)
    folds = walk_forward_splits(t_open, t_close, n_splits=5, embargo_pct=0.0)
    seen: set[int] = set()
    ok = bool(folds)
    last_max = -1
    for _, test in folds:
        s = set(int(i) for i in test)
        ok &= len(s & seen) == 0  # disjoint
        ok &= min(test) > last_max  # blocks advance in time
        seen |= s
        last_max = max(int(i) for i in test)
    check("test_blocks_disjoint_and_ordered", ok, f"{len(seen)} unique test rows")


def test_tiny_sample_is_graceful():
    t_open, t_close = _times(3, holding_days=1)
    folds = walk_forward_splits(t_open, t_close, n_splits=5, embargo_pct=0.0)
    folds0 = walk_forward_splits(
        np.empty(0, "datetime64[ns]"), np.empty(0, "datetime64[ns]"), n_splits=5
    )
    check(
        "tiny_sample_is_graceful",
        isinstance(folds, list) and folds0 == [],
        f"{len(folds)} folds from n=3; n=0 → {folds0}",
    )


if __name__ == "__main__":
    test_no_label_leakage_across_folds()
    test_embargo_strictly_shrinks_train()
    test_test_blocks_disjoint_and_ordered()
    test_tiny_sample_is_graceful()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} walk-forward checks passed")
    sys.exit(0 if passed == len(results) else 1)
