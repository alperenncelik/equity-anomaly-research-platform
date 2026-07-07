"""
ml/ — OFFLINE machine-learning harness (Phase 1: meta-labeling).

Strictly additive and OFFLINE. Nothing here is imported by the live trading
pipeline, the scheduler, or the Docker image; it reads the leak-free observation
dataset captured in Phase 0 (`analytics.trade_journal`) and trains a SECONDARY
"meta-labeling" classifier that scores each primary strategy signal with a
P(win). A later phase (shadow gate) may consume those scores; the deterministic
strategies and the rule-based risk engine are never replaced.

Layers
------
- `dataset`      — pure: closed observations → per-strategy feature matrices (X),
                   binary labels (y), and decision/exit time vectors. numpy only.
- `walk_forward` — pure: leak-free expanding-window splits with purge + embargo.
- `meta_label`   — trainer/evaluator; LAZY-imports scikit-learn so importing the
                   package (or `dataset`/`walk_forward`) never requires sklearn.

scikit-learn / joblib live in requirements-dev.txt only.
"""

from __future__ import annotations

from .dataset import Dataset, SanityPolicy, load_datasets
from .scorer import MetaScorer, get_scorers
from .shadow import shadow_report
from .walk_forward import walk_forward_splits

__all__ = [
    "Dataset",
    "SanityPolicy",
    "load_datasets",
    "walk_forward_splits",
    "MetaScorer",
    "get_scorers",
    "shadow_report",
]
