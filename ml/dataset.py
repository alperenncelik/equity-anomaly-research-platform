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

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# ── training-set data sanity ─────────────────────────────────────────────────
# A read-time boundary (mirrors the live guards' philosophy) that keeps phantom/
# bad-data trades OUT of X/y. NON-destructive: excluded rows are simply skipped —
# never deleted from the table, never relabeled. Thresholds are committed in
# config.settings BEFORE any card is exported; the two side-aware bounds below are
# mathematical identities, not tunables:
#   * a cash long cannot lose more than 100% of notional  → return floor -1.0
#   * a short cannot gain more than 100% (price floors at 0) → return ceil +1.0
# A tiny epsilon keeps a genuine -100% wipeout (exactly -1.0) trainable.
_LONG_RETURN_FLOOR = -1.0
_SHORT_RETURN_CEIL = 1.0
_RETURN_EPS = 1e-9

# ── feature vocabularies (fixed → stable, deterministic columns) ──────────────
COMMON_NUMERIC = ["size_usd", "vix", "yield_curve_spread", "growth", "macro_confidence"]
PAIRS_NUMERIC = ["z_score", "half_life", "hedge_ratio", "pairs_confidence"]
PEAD_NUMERIC = [
    "earnings_surprise_pct",
    "revenue_surprise_pct",
    "sentiment_score",
    "pead_confidence",
]

# One-hot categoricals: {field: ordered category vocabulary}. An unknown/missing
# value encodes as all-zeros (no column gets a spurious 1).
COMMON_CATEGORICAL = {
    "regime": ["risk_on", "neutral", "risk_off"],
    "side": ["long", "short"],
}
PEAD_CATEGORICAL = {"drift_direction": ["long", "short", "skip"]}

_NUMERIC = {"pairs": COMMON_NUMERIC + PAIRS_NUMERIC, "pead": COMMON_NUMERIC + PEAD_NUMERIC}
_CATEGORICAL = {
    "pairs": dict(COMMON_CATEGORICAL),
    "pead": {**COMMON_CATEGORICAL, **PEAD_CATEGORICAL},
}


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
    X: np.ndarray  # (n, d) float64, NaN = unavailable
    y: np.ndarray  # (n,) int {0,1}: 1 = win
    returns: np.ndarray  # (n,) float realized_return_pct (may be NaN)
    t_open: np.ndarray  # (n,) datetime64[ns], decision time
    t_close: np.ndarray  # (n,) datetime64[ns], exit time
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


@dataclass(frozen=True)
class SanityPolicy:
    """Committed data-sanity thresholds for the training set (from config)."""

    min_entry_price: float  # reuse of live order_min_price_usd
    max_abs_return: float  # ml_max_plausible_return_pct
    quarantine_tickers: frozenset  # ml_quarantine_tickers
    quarantine_obs_ids: frozenset  # ml_quarantine_obs_ids

    @classmethod
    def from_settings(cls, settings=None) -> "SanityPolicy":
        if settings is None:
            from config.settings import get_settings

            settings = get_settings()
        return cls(
            min_entry_price=float(settings.order_min_price_usd),
            max_abs_return=float(settings.ml_max_plausible_return_pct),
            quarantine_tickers=_csv_set(settings.ml_quarantine_tickers),
            quarantine_obs_ids=_csv_set(settings.ml_quarantine_obs_ids),
        )


def _csv_set(raw) -> frozenset:
    """Parse a comma-separated config string → frozenset of non-empty tokens."""
    if not raw:
        return frozenset()
    return frozenset(tok.strip() for tok in str(raw).split(",") if tok.strip())


def _is_trainable(o: dict, policy: SanityPolicy) -> tuple[bool, str]:
    """Pure predicate: may this CLOSED observation enter the trainable matrix?

    Returns (True, "") when the row looks like a real outcome, else (False,
    reason). Conservative by design — a row is kept unless it clearly matches a
    phantom/bad-data signature, so legitimate large-but-plausible losses stay.
    """
    ticker, obs_id = o.get("ticker"), o.get("obs_id")
    if ticker in policy.quarantine_tickers or obs_id in policy.quarantine_obs_ids:
        return False, "quarantined"

    ret = o.get("realized_return_pct")
    if ret is None:
        return False, "non_finite_return"
    try:
        r = float(ret)
    except (TypeError, ValueError):
        return False, "non_finite_return"
    if not math.isfinite(r):
        return False, "non_finite_return"

    # Sub-$1 entry price = halted/delisted/stale signature (single-name only; a
    # combined pair has no single entry_price, so this is None and skipped).
    entry = o.get("entry_price")
    if entry is not None:
        try:
            ep = float(entry)
        except (TypeError, ValueError):
            ep = None
        if ep is not None and ep < policy.min_entry_price:
            return False, "subfloor_entry_price"

    # Side-aware mathematical impossibilities (single-name pead only; pairs
    # returns are combined/market-neutral so directional bounds don't apply).
    if o.get("strategy") == "pead":
        side = str(o.get("side") or "").lower()
        if side == "long" and r < _LONG_RETURN_FLOOR - _RETURN_EPS:
            return False, "impossible_long_loss"
        if side == "short" and r > _SHORT_RETURN_CEIL + _RETURN_EPS:
            return False, "impossible_short_gain"

    if abs(r) > policy.max_abs_return:
        return False, "implausible_magnitude"

    return True, ""


def build_matrix(
    observations: list[dict],
    strategy: str,
    drop_flat: bool = True,
    policy: SanityPolicy | None = None,
) -> Dataset:
    """
    Pure: build one strategy's Dataset from already-loaded observation dicts
    (each shaped like `TradeJournal.export_observations()` output). Only CLOSED
    rows of this strategy with a usable label are included; rows are sorted by
    decision time (`opened_at`) so downstream time-series splits are honest.

    A data-sanity filter (`_is_trainable`, thresholds from `SanityPolicy`, default
    resolved from config) drops phantom/bad-data rows so a poisoned trade can never
    reach the model. The underlying table is never mutated — this is read-time only.
    """
    cols = feature_names(strategy)
    numeric = _NUMERIC[strategy]
    categorical = _CATEGORICAL[strategy]
    policy = policy if policy is not None else SanityPolicy.from_settings()

    rows, ys, rets, t_open, t_close, ids = [], [], [], [], [], []
    for o in observations:
        if o.get("strategy") != strategy or o.get("status") != "closed":
            continue
        y = _label_to_binary(o.get("label"), drop_flat)
        if y is None:
            continue
        trainable, _reason = _is_trainable(o, policy)
        if not trainable:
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
        order = np.argsort(pd.to_datetime(t_open, utc=True, errors="coerce").values, kind="stable")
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


def load_datasets(
    journal=None,
    drop_flat: bool = True,
    strategies=("pairs", "pead"),
    policy: SanityPolicy | None = None,
) -> dict[str, Dataset]:
    """
    Build per-strategy Datasets from the trade journal's observations. Injects the
    documented singleton by default; pass a TradeJournal for tests. The data-sanity
    policy defaults to the committed config thresholds. Returns {strategy: Dataset};
    a strategy with no closed rows yields an empty Dataset.
    """
    if journal is None:
        from analytics.trade_journal import get_journal

        journal = get_journal()
    policy = policy if policy is not None else SanityPolicy.from_settings()
    observations = journal.export_observations()
    return {
        s: build_matrix(observations, s, drop_flat=drop_flat, policy=policy) for s in strategies
    }
