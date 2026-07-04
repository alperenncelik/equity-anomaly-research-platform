"""tests/test_fold_embargo.py — the ADDITIVE embargo_days option of
statarb.walkforward.generate_folds.

Guards three properties:
1. Default (embargo_days=0) is byte-identical to the historical fold geometry —
   existing walk-forward results are unaffected.
2. embargo_days=E leaves exactly E rows between IS end and OOS start, and those
   rows belong to NEITHER block.
3. A fold whose (embargoed) OOS block would run past the data end is skipped,
   never fabricated.
"""

from __future__ import annotations

from datetime import date, timedelta

from statarb.walkforward import generate_folds


def _dates(n: int, start: date = date(2024, 1, 1)) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def test_embargo_zero_is_identical_to_default():
    dates = _dates(300)
    base, base_skip = generate_folds(dates, dates[0], train_days=100, test_days=50, step_days=50)
    emb0, emb0_skip = generate_folds(
        dates, dates[0], train_days=100, test_days=50, step_days=50, embargo_days=0
    )
    assert [f.to_dict() for f in base] == [f.to_dict() for f in emb0]
    assert base_skip == emb0_skip
    # sanity: historical geometry — OOS starts immediately after IS
    assert all(f.oos_start_idx == f.is_end_idx + 1 for f in base)


def test_embargo_gap_rows_belong_to_neither_block():
    dates = _dates(300)
    folds, _ = generate_folds(
        dates, dates[0], train_days=100, test_days=50, step_days=50, embargo_days=5
    )
    assert folds, "expected at least one fold"
    for f in folds:
        assert f.oos_start_idx == f.is_end_idx + 1 + 5
        gap = set(range(f.is_end_idx + 1, f.oos_start_idx))
        assert len(gap) == 5
        is_rows = set(range(f.is_start_idx, f.is_end_idx + 1))
        oos_rows = set(range(f.oos_start_idx, f.oos_end_idx + 1))
        assert not gap & is_rows and not gap & oos_rows


def test_embargo_tail_fold_skipped_not_fabricated():
    # 100 IS + 5 embargo + 50 OOS needs 155 rows; give 154 → zero folds, one skip.
    dates = _dates(154)
    folds, skipped = generate_folds(
        dates, dates[0], train_days=100, test_days=50, step_days=50, embargo_days=5
    )
    assert folds == []
    assert len(skipped) == 1 and "skipped, not fabricated" in skipped[0]["reason"]
    # without the embargo the same data fits exactly one fold
    folds0, _ = generate_folds(dates, dates[0], train_days=100, test_days=50, step_days=50)
    assert len(folds0) == 1


def test_negative_embargo_clamped_to_zero():
    dates = _dates(300)
    neg, _ = generate_folds(
        dates, dates[0], train_days=100, test_days=50, step_days=50, embargo_days=-3
    )
    base, _ = generate_folds(dates, dates[0], train_days=100, test_days=50, step_days=50)
    assert [f.to_dict() for f in neg] == [f.to_dict() for f in base]
