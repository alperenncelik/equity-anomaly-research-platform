"""
scripts/train_meta_models.py — OFFLINE: export per-strategy meta-label model cards.

Run on a machine with the dev deps (scikit-learn). It reads the trade journal's
captured observations, trains a logistic model per strategy, and writes a
dependency-free model card ({strategy}.json) into the card directory the live
scorer reads (settings.ml_model_card_dir, else <db dir>/meta_models). The 24/7
trading box never trains — it only reads these cards with pure numpy.

Workflow:
    1. (locally / dev)  python scripts/train_meta_models.py
    2. ship the cards to the server's persistent volume, e.g.:
         rsync -avz analytics/meta_models/ root@<host>:/root/hedge_fund/data/meta_models/
       (or copy into the appdata volume path the container mounts at /app/data)
    3. the live scorer picks them up on the next decision (shadow mode).

A strategy without enough closed observations simply gets no card (and shadow
scoring stays inert for it) — never a fabricated model.
"""

from __future__ import annotations

import os

from analytics.trade_journal import get_journal
from ml.dataset import load_datasets
from ml.meta_label import export_logistic_card
from ml.scorer import default_card_dir


def main() -> int:
    journal = get_journal()
    out_dir = default_card_dir()
    os.makedirs(out_dir, exist_ok=True)
    print(f"card dir: {out_dir}")
    for strat, ds in load_datasets(journal=journal).items():
        path = os.path.join(out_dir, f"{strat}.json")
        card = export_logistic_card(ds, path=path)
        if card is None:
            print(f"[{strat}] no card — insufficient/single-class (closed obs={ds.n})")
        else:
            print(
                f"[{strat}] exported {path} | n_train={card['n_train']} "
                f"oos_status={card['oos_status']} oos={card['oos']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
