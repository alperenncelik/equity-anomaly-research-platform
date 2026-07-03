# ML Phase 2 — shadow-mode scoring

Phase 1 trains a meta-labeling model offline ([docs/ml/ml-phase1.md](ml-phase1.md)).
Phase 2 lets the **live** system record what that model *would* say about each
signal — its `P(win)` — at decision time, **without changing any sizing or
order**. It's a dress rehearsal: collect the model's live predictions next to the
realized outcomes so we can judge it before ever letting it touch a trade.

## How it stays leak-free of scikit-learn at runtime

The 24/7 box has no scikit-learn (kept offline-only in Phase 1). So the trained
model is exported to a dependency-free **model card** (JSON) and the live path
scores it with **pure numpy**:

```
OFFLINE (dev, sklearn)                         LIVE (scheduler, numpy only)
  journal → train logistic  ──export──▶  {strategy}.json  ──read──▶  P(win) per signal
  ml.meta_label.export_logistic_card        model card        ml.scorer.MetaScorer
```

Inference is exactly the linear pipeline the card encodes — impute (median) →
standardize → `sigmoid(coef·z + intercept)` — and a test asserts it reproduces
sklearn's `predict_proba` to 1e-6. Only the **logistic** model is exported (it's a
handful of weights); gradient boosting stays an offline analysis tool.

## What runs live (additive, best-effort)

In `execute_node`, right after the Phase-0 observation snapshot is built, each
observation is scored and the result stored in a new `ml_observations.meta_score`
column (added by an additive migration). This is wrapped best-effort and gated by
`ML_SHADOW_ENABLED` — a scoring hiccup never blocks trading, and with **no card
present it's completely inert** (`meta_score` stays NULL). Sizing, orders, and the
risk gate are untouched.

## Producing & shipping a card

```bash
# offline / dev (has scikit-learn)
python scripts/train_meta_models.py        # writes <card dir>/{pairs,pead}.json
```

The card dir is `ML_MODEL_CARD_DIR`, or — when unset — `<analytics DB dir>/meta_models`,
which on the server resolves under the persistent `appdata` volume
(`/app/data/meta_models`). So shipping a card is just copying the JSON onto that
volume (e.g. `rsync` into `/root/hedge_fund/data/meta_models/`); the live scorer
picks it up on the next decision. No image rebuild, no compose change. A strategy
without enough closed observations produces **no card** and stays inert.

## Evaluating the shadow (the payoff)

`ml.shadow.shadow_report()` compares the stored `meta_score` against the realized
`label` over CLOSED observations — per strategy, pure numpy (rank-AUC, precision
at threshold, Brier, base rate), so it runs even on the trading box:

```python
from ml.shadow import shadow_report
shadow_report()   # {'pairs': {'n':..,'auc':..,'precision_at_threshold':..,..}, 'pead': {...}}
```

Promote to a real gate (Phase 3) only after a model is consistently good
out-of-sample **and** in this live shadow — never before.

## Config (`ML_*`)

| Setting | Default | Meaning |
|---------|---------|---------|
| `ML_SHADOW_ENABLED` | `true` | compute + store `meta_score` at decision time (inert without a card) |
| `ML_MODEL_CARD_DIR` | `""` | card directory; empty → `<analytics DB dir>/meta_models` (persistent volume) |

## Tests (network-free)

`tests/test_ml_scorer.py` — numpy scorer matches sklearn to 1e-6, JSON round-trip,
and defensive None paths (missing / malformed / wrong-schema / wrong-strategy
card); `importorskip`s sklearn. `tests/test_ml_shadow.py` — pure-numpy AUC known
cases, report counts/AUC, and that unscored rows are ignored.

## Next (Phase 3)

Monitoring (track live shadow metrics over time), scheduled offline retrain +
re-export, and — once trust is earned — an additive sizing/skip gate that consumes
`P(win)` within the existing risk caps.
