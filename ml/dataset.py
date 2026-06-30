"""
ml/dataset.py — turn captured observations into a trainable matrix (PURE).

Reads the Phase-0 `ml_observations` (via `TradeJournal.export_observations()`),
keeps only CLOSED rows (those have a realized label), and builds ONE feature
matrix per strategy ("pairs", "pead"). The two strategies have different feature
spaces, so they are kept separate — meta-labeling is per-strategy.

Guarantees
----------
* Leak-free by construction: only decision-time `features` become X; the outcome
  (`label`, `realized_return_pct`) becomes y. No outcome field ever enters X.
* No fabrication: an unavailable feature stays NaN (never 0); a row missing a
  usable label is dropped, not guessed.
* Deterministic column order via fixed feature/category vocabularies, so X has a
  stable shape regardless of which categories happen to appear in a sample.
* numpy/pandas only — no scikit-learn import here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# ── feature vocabularies (fixed → stable, deterministic columns) ──────────────
COMMON_NUMERIC = ["size_usd", "vix", "yield_curve_spread", "growth", "macro_confidence"]
PAIRS_NUMERIC = ["z_score", "half_life", "hedge_ratio", "pairs_confidence"]
PEAD_NUMERIC = ["earnings_surprise_pct", "revenue_surprise_pct", "sentiment_score",
                "pead_confidence"]

# One-hot categoricals: {field: ordered category vocabulary}. An unknown/missing
# value encodes as all-zeros (no column gets a spurious 1).
COMMON_CATEGORICAL = {
    "regime": ["risk_on", "neutral", "risk_off"],
    "side": ["long", "short"],
}
PEAD_CATEGORICAL = {"drift_direction": ["long", "short", "skip"]}

_NUMERIC = {"pairs": COMMON_NUMERIC + PAIRS_NUMERIC, "pead": COMMON_NUMERIC + PEAD_NUMERIC}
_CATEGORICAL = {"pairs": dict(COMMON_CATEGORICAL),
                "pead": {**COMMON_CATEGORICAL, **PEAD_CATEGORICAL}}


def feature_names(strategy: str) -> list[str]:
    """Deterministic column names for a strategy's matrix (numeric, then one-hot)."""
    cols = list(_NUMERIC[strategy])
    for field_name, vocab in _CATEGORICAL[strategy].items():
        cols += [f"{field_name}={v}" for v in vocab]
    return cols


@dataclass
class Dataset:
    """A per-strategy trainable matrix. X may contain NaN (impute downstream)."""
    strategy: str
    feature_names: list[str]
    X: np.ndarray                       # (n, d) float64, NaN = unavailable
    y: np.ndarray                       # (n,) int {0,1}: 1 = win
    returns: np.ndarray                 # (n,) float realized_return_pct (may be NaN)
    t_open: np.ndarray                  # (n,) datetime64[ns], decision time
    t_close: np.ndarray                 # (n,) datetime64[ns], exit time
    obs_ids: list[str] = field(default_factory=list)

    @property
    def n(self) -> int:
        return int(self.X.shape[0])

    @property
    def n_pos(self) -> int:
        return int(self.y.sum())

    def __len__(self) -> int:
        return self.n


def _num(v) -> float:
    """Native float or NaN — preserves 'unavailable' as NaN, never 0."""
    if v is None:
        return float("nan")
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if f == f else float("nan")


def _onehot(value, vocab: list[str]) -> list[float]:
    return [1.0 if value == v else 0.0 for v in vocab]


def _label_to_binary(label, drop_flat: bool):
    """win→1, loss→0, flat→0 (or None to drop when drop_flat)."""
    if label == "win":
        return 1
    if label == "loss":
        return 0
    if label == "flat":
        return None if drop_flat else 0
    return None  # unknown/missing label → drop


def build_matrix(observations: list[dict], strategy: str,
                 drop_flat: bool = True) -> Dataset:
    """
    Pure: build one strategy's Dataset from already-loaded observation dicts
    (each shaped like `TradeJournal.export_observations()` output). Only CLOSED
    rows of this strategy with a usable label are included; rows are sorted by
    decision time (`opened_at`) so downstream time-series splits are honest.
    """
    cols = feature_names(strategy)
    numeric = _NUMERIC[strategy]
    categorical = _CATEGORICAL[strategy]

    rows, ys, rets, t_open, t_close, ids = [], [], [], [], [], []
    for o in observations:
        if o.get("strategy") != strategy or o.get("status") != "closed":
            continue
        y = _label_to_binary(o.get("label"), drop_flat)
        if y is None:
            continue
        feats = o.get("features") or {}
        vec = [_num(feats.get(name)) for name in numeric]
        for field_name, vocab in categorical.items():
            vec += _onehot(feats.get(field_name), vocab)
        rows.append(vec)
        ys.append(y)
        rets.append(_num(o.get("realized_return_pct")))
        t_open.append(o.get("opened_at"))
        t_close.append(o.get("closed_at"))
        ids.append(o.get("obs_id"))

    if rows:
        X = np.asarray(rows, dtype="float64")
        order = np.argsort(pd.to_datetime(t_open, utc=True, errors="coerce").values,
                           kind="stable")
    else:
        X = np.empty((0, len(cols)), dtype="float64")
        order = np.empty((0,), dtype=int)

    def _dt(seq) -> np.ndarray:
        """Reorder ISO timestamps by `order` → naive datetime64[ns] (NaT-safe)."""
        if len(order) == 0:
            return np.empty((0,), dtype="datetime64[ns]")
        picked = [seq[i] for i in order]
        return pd.to_datetime(picked, utc=True, errors="coerce").tz_localize(None).values

    return Dataset(
        strategy=strategy,
        feature_names=cols,
        X=X[order] if len(order) else X,
        y=np.asarray([ys[i] for i in order], dtype=int),
        returns=np.asarray([rets[i] for i in order], dtype="float64"),
        t_open=_dt(t_open),
        t_close=_dt(t_close),
        obs_ids=[ids[i] for i in order],
    )


def load_datasets(journal=None, drop_flat: bool = True,
                  strategies=("pairs", "pead")) -> dict[str, Dataset]:
    """
    Build per-strategy Datasets from the trade journal's observations. Injects the
    documented singleton by default; pass a TradeJournal for tests. Returns
    {strategy: Dataset}; a strategy with no closed rows yields an empty Dataset.
    """
    if journal is None:
        from analytics.trade_journal import get_journal
        journal = get_journal()
    observations = journal.export_observations()
    return {s: build_matrix(observations, s, drop_flat=drop_flat) for s in strategies}
