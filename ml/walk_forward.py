"""
ml/walk_forward.py — leak-free time-series cross-validation (PURE, numpy only).

Plain k-fold leaks in finance two ways: (1) testing on the past with a model fit
on the future, and (2) overlapping label windows — an observation opened before
the test set but CLOSED during it carries test-period information into training.

`walk_forward_splits` avoids both:
  * Expanding window — fold k trains only on observations that decided before the
    test block, never after (no look-ahead).
  * Purge — drop any train observation whose label window (`opened_at`→`closed_at`)
    is still unresolved at the test block's start.
  * Embargo — additionally drop train observations resolving within an embargo gap
    just before the test block, to blunt serial-correlation leakage.

Indices returned reference the INPUT positions (the caller's row order), so they
apply directly to a `Dataset`'s X/y.
"""
from __future__ import annotations

import numpy as np

# datetime64 NaT cast to int64 is exactly the smallest int64 — used as the
# sentinel for "missing exit time" without a deprecated generic-unit cast.
_NAT = np.iinfo(np.int64).min


def walk_forward_splits(t_open, t_close, n_splits: int = 5,
                        embargo_pct: float = 0.0):
    """
    Yield up to `n_splits` (train_idx, test_idx) pairs of leak-free, time-ordered
    folds. `t_open`/`t_close` are array-likes of datetime64 (decision and exit
    times). `embargo_pct` is a fraction of the total time span used as the purge
    embargo. Folds whose train side is emptied by purging are skipped, so very
    small samples may yield fewer than `n_splits` folds (possibly none).
    """
    t_open = np.asarray(t_open, dtype="datetime64[ns]")
    t_close = np.asarray(t_close, dtype="datetime64[ns]")
    n = t_open.shape[0]
    folds: list[tuple[np.ndarray, np.ndarray]] = []
    if n < 2:
        return folds

    n_splits = int(max(1, min(n_splits, n - 1)))
    to_ns = t_open.astype("int64")
    tc_ns = t_close.astype("int64")
    # A missing exit time can't extend a label window — treat it as the open time.
    tc_eff = np.where(tc_ns == _NAT, to_ns, tc_ns)

    order = np.argsort(to_ns, kind="stable")          # original indices, time-sorted
    sorted_open = to_ns[order]
    span = max(int(sorted_open[-1] - sorted_open[0]), 1)
    embargo = int(max(0.0, embargo_pct) * span)

    # n_splits test blocks (skip the seed block 0 so the first fold has train data)
    edges = np.linspace(0, n, n_splits + 2).astype(int)
    for i in range(1, n_splits + 1):
        test = order[edges[i]:edges[i + 1]]
        train_all = order[:edges[i]]
        if test.size == 0 or train_all.size == 0:
            continue
        test_start = int(to_ns[test].min())
        # Keep only train rows whose label is fully resolved before the embargoed
        # test boundary — these cannot leak test-period information.
        keep = tc_eff[train_all] < (test_start - embargo)
        train = train_all[keep]
        if train.size:
            folds.append((train, test))
    return folds
