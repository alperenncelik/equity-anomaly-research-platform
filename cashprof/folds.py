"""cashprof/folds.py -- PURE expanding-window quarterly walk-forward geometry.

From 2015 onward, one fold per calendar quarter: rebalance on the first trading day of the
quarter, hold through the quarter (the test window), expanding train = ALL prior quarters,
minimum 12 training quarters before the first test quarter, step = 1 quarter, no train/test
overlap. The geometry is a function of the panel dates ONLY, so it is IDENTICAL across every
strategy that shares the panel. Per-strategy eligible/long/short counts are attached by the
engine. No IO, no network.
"""

from __future__ import annotations

from datetime import date


def _quarter_key(d: date) -> tuple[int, int]:
    return (d.year, (d.month - 1) // 3)


def quarterly_rebalance_rows(dates: list, window_start_iso: str) -> list[int]:
    """Row indices in `dates` that are the FIRST trading day of each calendar quarter on or
    after window_start (ascending). `dates` is a list of datetime.date, ascending."""
    start = date.fromisoformat(window_start_iso)
    out: list[int] = []
    prev_key: tuple[int, int] | None = None
    for i, d in enumerate(dates):
        if d < start:
            continue
        k = _quarter_key(d)
        if k != prev_key:
            out.append(i)
            prev_key = k
    return out


def build_quarterly_folds(
    dates: list, window_start_iso: str, min_train_quarters: int
) -> tuple[list[int], list[dict]]:
    """Return (rebalance_rows, folds). A fold exists for each quarter with >= min_train_
    quarters of prior quarters. Fold metadata: fold number, train start/end, test start/end,
    train obs (daily rows), test obs (daily rows), train_quarters, and the row indices."""
    rebalance_rows = quarterly_rebalance_rows(dates, window_start_iso)
    folds: list[dict] = []
    for qi in range(min_train_quarters, len(rebalance_rows)):
        test_start_idx = rebalance_rows[qi]
        test_end_idx = (
            rebalance_rows[qi + 1] - 1 if qi + 1 < len(rebalance_rows) else len(dates) - 1
        )
        train_start_idx = rebalance_rows[0]
        folds.append(
            {
                "fold": len(folds) + 1,
                "train_start": dates[train_start_idx].isoformat(),
                "train_end": dates[test_start_idx - 1].isoformat(),
                "test_start": dates[test_start_idx].isoformat(),
                "test_end": dates[test_end_idx].isoformat(),
                "train_quarters": int(qi),
                "train_obs": int(test_start_idx - train_start_idx),
                "test_obs": int(test_end_idx - test_start_idx + 1),
                "rebalance_idx": int(test_start_idx),
                "test_start_idx": int(test_start_idx),
                "test_end_idx": int(test_end_idx),
            }
        )
    return rebalance_rows, folds
