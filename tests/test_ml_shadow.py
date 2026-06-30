"""
test_ml_shadow.py — live shadow evaluation of stored meta_scores (PURE numpy).

No sklearn, no network. Inserts closed observations carrying a decision-time
meta_score into an in-memory journal and checks that shadow_report recovers the
right counts and a correct rank-AUC, and that the pure-numpy AUC matches known
cases. Also: a strategy with no scored rows reports n=0.
"""

import sys

import numpy as np

from analytics.trade_journal import TradeJournal, _obs_id
from ml.shadow import _auc, shadow_report

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _insert_closed(j, i, label, meta_score):
    run_date = "2026-03-01"
    ticker = f"P{i}"
    j.record_observation(
        {
            "run_date": run_date,
            "opened_at": f"2026-03-{i:02d}T15:30:00+00:00",
            "strategy": "pairs",
            "ticker": ticker,
            "pair_id": ticker,
            "side": "long",
            "size_usd": 1000.0,
            "regime": "risk_on",
            "features": {"z_score": 2.0},
            "meta_score": meta_score,
        }
    )
    j._close_observation(
        _obs_id(run_date, "pairs", ticker),
        entry_price=10.0,
        exit_price=11.0,
        realized_pnl=1.0,
        realized_return_pct=0.1,
        holding_days=2,
        label=label,
        exit_reason=None,
        closed_at=f"2026-03-{i + 1:02d}T21:00:00+00:00",
    )


def test_pure_numpy_auc_known_cases():
    perfect = _auc(np.array([0, 1, 1, 0]), np.array([0.1, 0.9, 0.8, 0.2]))
    reversed_ = _auc(np.array([0, 1]), np.array([0.9, 0.1]))
    one_class = _auc(np.array([1, 1, 1]), np.array([0.2, 0.5, 0.9]))
    ok = abs(perfect - 1.0) < 1e-9 and abs(reversed_ - 0.0) < 1e-9 and one_class is None
    check(
        "pure_numpy_auc_known_cases",
        ok,
        f"perfect={perfect} reversed={reversed_} one_class={one_class}",
    )


def test_shadow_report_recovers_counts_and_auc():
    j = TradeJournal(db_path=":memory:")
    # wins get high scores, losses low → near-perfect separation
    for i in range(1, 13):
        win = i % 2 == 0
        _insert_closed(j, i, "win" if win else "loss", 0.85 if win else 0.15)
    rep = shadow_report(journal=j)
    pairs, pead = rep["pairs"], rep["pead"]
    ok = pairs["n"] == 12 and abs(pairs["base_rate"] - 0.5) < 1e-9
    ok &= pairs["auc"] is not None and pairs["auc"] > 0.95
    ok &= pead == {"n": 0}  # no pead rows scored
    check("shadow_report_recovers_counts_and_auc", ok, f"pairs={pairs} pead={pead}")


def test_unscored_rows_are_ignored():
    j = TradeJournal(db_path=":memory:")
    _insert_closed(j, 1, "win", None)  # closed but no meta_score → ignored
    _insert_closed(j, 2, "win", 0.7)
    _insert_closed(j, 3, "loss", 0.3)
    rep = shadow_report(journal=j)
    check(
        "unscored_rows_are_ignored",
        rep["pairs"]["n"] == 2,
        f"n={rep['pairs']['n']} (None-score row excluded)",
    )


if __name__ == "__main__":
    test_pure_numpy_auc_known_cases()
    test_shadow_report_recovers_counts_and_auc()
    test_unscored_rows_are_ignored()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} shadow checks passed")
    sys.exit(0 if passed == len(results) else 1)
