"""
ml/meta_label.py — train + honestly evaluate a meta-labeling classifier.

A meta-labeling model is a SECONDARY classifier that scores each primary strategy
signal with P(win). It never produces a trade or a size on its own; a later
shadow-mode gate may consume the score. This module:

  1. refuses to train on too little data (insufficient_data) or on a single class,
  2. produces OUT-OF-SAMPLE predictions via the leak-free walk-forward harness
     (the only metrics you should trust on this much data),
  3. fits a final model on all rows for persistence/use,
  4. flags the model low_precision when its OOS precision is below the configured
     bar — so nobody gates real sizing on a model that hasn't earned it.

scikit-learn and joblib are imported LAZILY inside the functions, so importing
this module (or the rest of `ml/`) never requires them — the live image stays lean.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from .dataset import Dataset, load_datasets
from .walk_forward import walk_forward_splits

log = logging.getLogger(__name__)


@dataclass
class MetaModelResult:
    strategy: str
    status: str  # ok | low_precision | insufficient_data | single_class
    n: int
    n_pos: int
    n_folds: int
    metrics: dict  # JSON-safe native floats (OOS); {} when not evaluated
    feature_names: list[str]
    threshold: float = 0.5
    model: object | None = None  # fitted sklearn Pipeline, or None
    detail: str = ""
    oof_index: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=int))
    oof_score: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=float))

    @property
    def usable(self) -> bool:
        return self.status == "ok"


def _build_pipeline(model: str):
    """sklearn Pipeline: median-impute (NaN = unavailable) → scale → classifier."""
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    if model == "logistic":
        clf = LogisticRegression(max_iter=1000, class_weight="balanced")
    elif model == "gradient_boosting":
        clf = GradientBoostingClassifier(random_state=0)
    else:
        raise ValueError(f"unknown ml model: {model!r} (use 'gradient_boosting' or 'logistic')")
    return Pipeline(
        [
            # keep_empty_features keeps the column count stable (an all-NaN feature is
            # imputed with 0, not dropped) so an exported card aligns 1:1 with feature_names.
            ("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scale", StandardScaler()),
            ("clf", clf),
        ]
    )


def _oos_metrics(y_true: np.ndarray, y_score: np.ndarray, threshold: float) -> dict:
    """Out-of-sample classification metrics as native floats."""
    from sklearn.metrics import (
        brier_score_loss,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    y_pred = (y_score >= threshold).astype(int)
    both = len(np.unique(y_true)) == 2
    return {
        "auc": float(roc_auc_score(y_true, y_score)) if both else None,
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
        "brier": float(brier_score_loss(y_true, y_score)) if both else None,
        "base_rate": float(np.mean(y_true)),
        "n_oos": int(y_true.shape[0]),
    }


def train_meta_model(
    dataset: Dataset,
    *,
    model: str | None = None,
    n_splits: int | None = None,
    embargo_pct: float | None = None,
    min_train_obs: int | None = None,
    min_precision: float | None = None,
    threshold: float = 0.5,
    persist_path: str | None = None,
) -> MetaModelResult:
    """
    Train + walk-forward-evaluate a meta-labeling model for one strategy. Defaults
    come from settings.ml; pass overrides for tests. Never raises on too-little or
    single-class data — it returns a result whose `status` says why.
    """
    from config.settings import get_settings

    ml = get_settings().ml
    model = model or ml["ml_model"]
    n_splits = ml["ml_walk_forward_splits"] if n_splits is None else n_splits
    embargo_pct = ml["ml_embargo_pct"] if embargo_pct is None else embargo_pct
    min_train_obs = ml["ml_min_train_obs"] if min_train_obs is None else min_train_obs
    min_precision = ml["ml_min_precision"] if min_precision is None else min_precision

    base = dict(
        strategy=dataset.strategy,
        n=dataset.n,
        n_pos=dataset.n_pos,
        feature_names=dataset.feature_names,
        threshold=threshold,
    )

    if dataset.n < min_train_obs:
        return MetaModelResult(
            status="insufficient_data",
            n_folds=0,
            metrics={},
            detail=f"{dataset.n} closed obs < ml_min_train_obs={min_train_obs}",
            **base,
        )
    if len(np.unique(dataset.y)) < 2:
        return MetaModelResult(
            status="single_class",
            n_folds=0,
            metrics={},
            detail="only one outcome class present; cannot train",
            **base,
        )

    # ── out-of-sample evaluation via leak-free walk-forward ──────────────────────
    folds = walk_forward_splits(
        dataset.t_open, dataset.t_close, n_splits=n_splits, embargo_pct=embargo_pct
    )
    oof_idx, oof_score = [], []
    n_folds = 0
    for train_idx, test_idx in folds:
        if len(np.unique(dataset.y[train_idx])) < 2:
            continue  # a degenerate train fold can't fit a classifier
        pipe = _build_pipeline(model)
        pipe.fit(dataset.X[train_idx], dataset.y[train_idx])
        score = pipe.predict_proba(dataset.X[test_idx])[:, 1]
        oof_idx.append(test_idx)
        oof_score.append(score)
        n_folds += 1

    metrics: dict = {}
    if oof_idx:
        idx = np.concatenate(oof_idx)
        sc = np.concatenate(oof_score)
        metrics = _oos_metrics(dataset.y[idx], sc, threshold)

    # ── final model on all rows (for persistence / later shadow scoring) ─────────
    final = _build_pipeline(model)
    final.fit(dataset.X, dataset.y)
    if persist_path:
        import joblib

        joblib.dump(
            {
                "model": final,
                "feature_names": dataset.feature_names,
                "strategy": dataset.strategy,
                "threshold": threshold,
            },
            persist_path,
        )

    if not metrics:
        status, detail = "insufficient_data", "no usable walk-forward folds for OOS eval"
    elif metrics["precision"] >= min_precision:
        status, detail = "ok", ""
    else:
        status = "low_precision"
        detail = f"OOS precision {metrics['precision']:.3f} < ml_min_precision={min_precision}"

    res = MetaModelResult(
        status=status, n_folds=n_folds, metrics=metrics, model=final, detail=detail, **base
    )
    if oof_idx:
        res.oof_index = np.concatenate(oof_idx)
        res.oof_score = np.concatenate(oof_score)
    log.info(
        "[ml] meta-model %s: status=%s n=%d folds=%d %s",
        dataset.strategy,
        status,
        dataset.n,
        n_folds,
        metrics or "",
    )
    return res


def train_all(journal=None, **kwargs) -> dict[str, MetaModelResult]:
    """Train a meta-model per strategy from the journal's observations."""
    return {s: train_meta_model(ds, **kwargs) for s, ds in load_datasets(journal=journal).items()}


def export_logistic_card(
    dataset: Dataset,
    *,
    path: str | None = None,
    n_splits: int | None = None,
    embargo_pct: float | None = None,
    min_train_obs: int | None = None,
    threshold: float = 0.5,
) -> dict | None:
    """
    Fit a LOGISTIC model on all rows and serialize it to a dependency-free "model
    card" (medians + scaler + linear weights) that `ml.scorer` evaluates with pure
    numpy at runtime. Returns the card dict (and writes JSON if `path` given), or
    None when the data can't support a model (insufficient / single-class) — so a
    weak dataset simply produces no card and shadow scoring stays inert.
    """
    import json
    import os
    from datetime import datetime, timezone

    from analytics.trade_journal import FEATURE_SCHEMA_VERSION
    from config.settings import get_settings

    from .scorer import CARD_SCHEMA

    ml = get_settings().ml
    n_splits = ml["ml_walk_forward_splits"] if n_splits is None else n_splits
    embargo_pct = ml["ml_embargo_pct"] if embargo_pct is None else embargo_pct
    min_train_obs = ml["ml_min_train_obs"] if min_train_obs is None else min_train_obs

    if dataset.n < min_train_obs or len(np.unique(dataset.y)) < 2:
        return None

    pipe = _build_pipeline("logistic")
    pipe.fit(dataset.X, dataset.y)
    imp, sc, clf = pipe.named_steps["impute"], pipe.named_steps["scale"], pipe.named_steps["clf"]
    res = train_meta_model(
        dataset,
        model="logistic",
        n_splits=n_splits,
        embargo_pct=embargo_pct,
        min_train_obs=min_train_obs,
        threshold=threshold,
    )

    card = {
        "schema": CARD_SCHEMA,
        "strategy": dataset.strategy,
        "model": "logistic",
        "feature_names": list(dataset.feature_names),
        "impute_median": [float(v) for v in imp.statistics_],
        "scaler_mean": [float(v) for v in sc.mean_],
        "scaler_scale": [float(v) for v in sc.scale_],
        "coef": [float(v) for v in clf.coef_[0]],
        "intercept": float(clf.intercept_[0]),
        "threshold": float(threshold),
        "feature_schema_version": int(FEATURE_SCHEMA_VERSION),
        "n_train": int(dataset.n),
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "oos_status": res.status,
        "oos": res.metrics,
    }
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w") as fh:
            json.dump(card, fh, indent=2)
        log.info("[ml] exported %s card → %s (oos_status=%s)", dataset.strategy, path, res.status)
    return card
