# ML Phase 1 — offline meta-labeling harness

Phase 0 captures a leak-free `(features → outcome)` dataset
([docs/ml/ml-capture.md](ml-capture.md)). Phase 1 is the **offline** machinery that
turns those rows into a trained, honestly-evaluated **meta-labeling** model. It is
strictly additive and never touches the live trading path.

## What meta-labeling is (and isn't)

A meta-labeling model is a **secondary** classifier that scores each *primary*
strategy signal with `P(win)`. It does **not** generate trades, pick names, or
size positions — the deterministic strategies and the rule-based risk engine keep
doing that. A later phase may use the score as a **shadow gate** (size up / skip a
low-confidence signal). Until a model has earned trust on out-of-sample data, it
gates nothing.

## Why this can start now (no 6-month wait)

The *harness* — dataset assembly, leak-free cross-validation, training, honest
metrics, and the guardrails — is fully testable on synthetic data today. As live
capture accumulates closed observations, the same harness trains on real rows
with zero code change. The trainer **refuses to fit** below `ML_MIN_TRAIN_OBS`
closed observations, so it never fabricates a model from noise.

## Package (`ml/`, offline-only)

| Module | Role | Deps |
|--------|------|------|
| `ml/dataset.py` | closed observations → per-strategy `Dataset` (X with NaN for unavailable, binary y, decision/exit times). Deterministic columns. | numpy, pandas |
| `ml/walk_forward.py` | leak-free expanding-window CV with **purge** + **embargo**. | numpy |
| `ml/meta_label.py` | train + out-of-sample evaluate; insufficient-data / single-class guards; final model + persistence. | scikit-learn, joblib (**lazy**) |

`scikit-learn`/`joblib` are in `requirements-dev.txt` only and imported lazily, so
the 24/7 scheduler and the Docker image never need them.

## Leak-free by construction

- **Per strategy.** Pairs and PEAD have different feature spaces and are modeled
  separately.
- **X is decision-time only.** Outcome fields (`label`, `realized_return_pct`)
  never enter X.
- **Purge.** A training row whose label window (`opened_at`→`closed_at`) is still
  unresolved when the test block opens is dropped — overlapping holding periods
  can't leak.
- **Embargo.** Train rows resolving within `ML_EMBARGO_PCT` of the test boundary
  are also dropped, blunting serial-correlation leakage.
- **No fabrication.** Unavailable features stay NaN (median-imputed inside the
  pipeline, never pre-filled with 0); too little / single-class data returns a
  status, not a model.

## Usage

```python
from ml.meta_label import train_all
results = train_all()              # {'pairs': MetaModelResult, 'pead': MetaModelResult}
r = results["pairs"]
print(r.status, r.n, r.metrics)    # e.g. 'insufficient_data' early on
if r.usable:                       # status == 'ok'
    proba = r.model.predict_proba(X)[:, 1]
```

`MetaModelResult.status` is one of `ok` · `low_precision` · `insufficient_data` ·
`single_class`. Out-of-sample `metrics` carry `auc`, `precision`, `recall`, `f1`,
`brier`, `base_rate`, `n_oos` — computed only on walk-forward test folds (the seed
block is never scored), so they don't flatter the model.

## Config (`config/settings.py`, `ML_*`)

| Setting | Default | Meaning |
|---------|---------|---------|
| `ML_MIN_TRAIN_OBS` | 60 | below this many closed obs → `insufficient_data` |
| `ML_WALK_FORWARD_SPLITS` | 5 | expanding-window folds |
| `ML_EMBARGO_PCT` | 0.02 | embargo as a fraction of the time span |
| `ML_MODEL` | `gradient_boosting` | `gradient_boosting` \| `logistic` |
| `ML_MIN_PRECISION` | 0.55 | OOS precision bar for `ok` vs `low_precision` |

## Tests (network-free)

`tests/test_ml_dataset.py` (columns/NaN/label/sort/separation/round-trip),
`tests/test_ml_walk_forward.py` (no leakage, embargo shrinks train, disjoint
ordered blocks, tiny-sample graceful), `tests/test_ml_meta_label.py` (guards,
learnable-data trains + scores, seed block excluded from OOS). The meta-label
suite `importorskip`s scikit-learn.

## Next (Phase 2+)

Shadow-mode scoring gate (additive agent/adapter) that logs `P(win)` alongside
each live signal without changing sizing; promote to an actual gate only after a
model is consistently `ok` out-of-sample. Then monitoring + scheduled retrain.
Optionally, a point-in-time **historical backfill** (connectors gain as-of/end-date
methods) to enlarge the training set for pairs + macro, where reconstruction is
clean; PEAD sentiment/fundamentals stay null for history (no fabrication).
