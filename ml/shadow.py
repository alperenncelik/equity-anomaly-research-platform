"""
ml/shadow.py — evaluate the SHADOW scores the live system stored (PURE numpy).

Phase 2 records each signal's decision-time `meta_score` (P(win)) next to its
eventual realized `label`. This module compares the two on CLOSED observations to
answer "is the model any good live?" — without scikit-learn, so it can run on the
trading box. Metrics are descriptive only; nothing here changes trading.
"""

from __future__ import annotations

import numpy as np


def _avg_ranks(s: np.ndarray) -> np.ndarray:
    """Tie-aware 1-based average ranks (for a rank/Mann-Whitney AUC)."""
    order = np.argsort(s, kind="mergesort")
    s_sorted = s[order]
    out_sorted = np.empty(len(s), dtype="float64")
    i, n = 0, len(s)
    while i < n:
        j = i
        while j + 1 < n and s_sorted[j + 1] == s_sorted[i]:
            j += 1
        out_sorted[i : j + 1] = (i + j) / 2.0 + 1.0
        i = j + 1
    ranks = np.empty(n, dtype="float64")
    ranks[order] = out_sorted
    return ranks


def _auc(y: np.ndarray, s: np.ndarray) -> float | None:
    n_pos = int(y.sum())
    n_neg = int(len(y) - n_pos)
    if n_pos == 0 or n_neg == 0:
        return None
    ranks = _avg_ranks(s)
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def _strategy_report(rows: list[dict], threshold: float) -> dict:
    y = np.array([1 if r["label"] == "win" else 0 for r in rows], dtype=int)
    s = np.array([float(r["meta_score"]) for r in rows], dtype="float64")
    pred = s >= threshold
    tp = int(np.sum(pred & (y == 1)))
    fp = int(np.sum(pred & (y == 0)))
    precision = (tp / (tp + fp)) if (tp + fp) else None
    return {
        "n": int(len(rows)),
        "base_rate": float(np.mean(y)),
        "auc": _auc(y, s),
        "precision_at_threshold": precision,
        "threshold": float(threshold),
        "brier": float(np.mean((s - y) ** 2)),
        "predicted_positive": int(np.sum(pred)),
    }


def shadow_report(journal=None, threshold: float = 0.5, strategies=("pairs", "pead")) -> dict:
    """
    Per-strategy live calibration of the stored shadow scores: only CLOSED
    observations that actually carry a `meta_score` are scored. A strategy with no
    such rows reports {'n': 0}. AUC/precision are None until both outcome classes
    appear. Reads via the documented journal singleton unless one is injected.
    """
    if journal is None:
        from analytics.trade_journal import get_journal

        journal = get_journal()
    obs = journal.export_observations()
    out: dict[str, dict] = {}
    for strat in strategies:
        rows = [
            o
            for o in obs
            if o.get("strategy") == strat
            and o.get("status") == "closed"
            and o.get("meta_score") is not None
            and o.get("label") in ("win", "loss")
        ]
        out[strat] = _strategy_report(rows, threshold) if rows else {"n": 0}
    return out
