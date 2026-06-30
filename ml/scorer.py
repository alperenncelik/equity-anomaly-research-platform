"""
ml/scorer.py — dependency-free meta-label scorer (PURE numpy, runtime-safe).

The OFFLINE trainer exports a logistic model to a small JSON "model card"
(`ml.meta_label.export_logistic_card`). This module reads that card and computes
P(win) for a signal's decision-time features with nothing but numpy — so the
live scheduler / Docker image scores in SHADOW MODE without scikit-learn.

Inference = the exact linear pipeline the card encodes:
    impute (median) → standardize ((x-mean)/scale) → sigmoid(coef·z + intercept).

Everything is defensive: a missing, malformed, wrong-strategy, or wrong-schema
card yields `None` (unavailable), never a fabricated score and never an exception.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

CARD_SCHEMA = 1
_REQUIRED = (
    "schema",
    "strategy",
    "model",
    "feature_names",
    "impute_median",
    "scaler_mean",
    "scaler_scale",
    "coef",
    "intercept",
    "feature_schema_version",
)


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


@dataclass
class MetaScorer:
    strategy: str
    feature_names: list[str]
    median: np.ndarray
    mean: np.ndarray
    scale: np.ndarray
    coef: np.ndarray
    intercept: float
    threshold: float = 0.5

    def score(self, features: dict) -> float | None:
        """P(win) for one signal's features dict; unavailable inputs are imputed
        with the card's training medians. Returns a native float in [0, 1]."""
        try:
            raw = np.empty(len(self.feature_names), dtype="float64")
            for i, name in enumerate(self.feature_names):
                v = (features or {}).get(name)
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    f = np.nan
                raw[i] = f if f == f else np.nan
            miss = np.isnan(raw)
            raw[miss] = self.median[miss]
            z = (raw - self.mean) / self.scale
            return _sigmoid(float(np.dot(self.coef, z) + self.intercept))
        except Exception as e:  # a scorer must never break the caller
            log.warning("[ml.scorer] score failed for %s: %s", self.strategy, e)
            return None


def from_card(card: dict) -> MetaScorer | None:
    """Build a scorer from a card dict, or None if it's malformed / incompatible."""
    if not isinstance(card, dict) or any(k not in card for k in _REQUIRED):
        return None
    if card.get("schema") != CARD_SCHEMA or card.get("model") != "logistic":
        return None
    # Don't score across a feature-schema change — refuse rather than misalign.
    try:
        from analytics.trade_journal import FEATURE_SCHEMA_VERSION

        if int(card["feature_schema_version"]) != int(FEATURE_SCHEMA_VERSION):
            return None
    except Exception:
        pass
    try:
        names = list(card["feature_names"])
        d = len(names)
        median = np.asarray(card["impute_median"], dtype="float64")
        mean = np.asarray(card["scaler_mean"], dtype="float64")
        scale = np.asarray(card["scaler_scale"], dtype="float64")
        coef = np.asarray(card["coef"], dtype="float64")
        if not (median.shape == mean.shape == scale.shape == coef.shape == (d,)):
            return None
        scale = np.where(scale == 0.0, 1.0, scale)  # guard zero-variance columns
        return MetaScorer(
            strategy=str(card["strategy"]),
            feature_names=names,
            median=median,
            mean=mean,
            scale=scale,
            coef=coef,
            intercept=float(card["intercept"]),
            threshold=float(card.get("threshold", 0.5)),
        )
    except Exception as e:
        log.warning("[ml.scorer] invalid card: %s", e)
        return None


def load_scorer(path: str) -> MetaScorer | None:
    """Load a scorer from a card JSON file; None if absent or unreadable."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path) as fh:
            return from_card(json.load(fh))
    except Exception as e:
        log.warning("[ml.scorer] could not load card %s: %s", path, e)
        return None


def default_card_dir() -> str:
    """Resolve the card directory: settings.ml_model_card_dir, else the analytics
    DB's directory + /meta_models (so cards persist on the journal's volume)."""
    from config.settings import get_settings

    s = get_settings()
    if s.ml_model_card_dir:
        return s.ml_model_card_dir
    db_dir = os.path.dirname(os.path.abspath(s.analytics_db_path))
    return os.path.join(db_dir, "meta_models")


class ScorerRegistry:
    """Per-strategy scorer lookup over a card directory ({strategy}.json), cached."""

    def __init__(self, card_dir: str) -> None:
        self.card_dir = card_dir
        self._cache: dict[str, MetaScorer | None] = {}
        self._lock = threading.Lock()

    def get(self, strategy: str) -> MetaScorer | None:
        with self._lock:
            if strategy not in self._cache:
                self._cache[strategy] = load_scorer(os.path.join(self.card_dir, f"{strategy}.json"))
            return self._cache[strategy]

    def score(self, strategy: str, features: dict) -> float | None:
        sc = self.get(strategy)
        return sc.score(features) if sc else None


# ── documented singleton ────────────────────────────────────────────────────────
_registry: ScorerRegistry | None = None
_registry_lock = threading.Lock()


def get_scorers() -> ScorerRegistry:
    """Process-wide scorer registry, built from settings on first use."""
    global _registry
    if _registry is None:
        with _registry_lock:
            if _registry is None:
                _registry = ScorerRegistry(default_card_dir())
    return _registry


def reset_scorers() -> None:
    """Drop the cached registry (tests / after a fresh card export)."""
    global _registry
    with _registry_lock:
        _registry = None
