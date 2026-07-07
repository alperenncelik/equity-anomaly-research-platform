"""
test_ml_dataset.py — closed observations → trainable matrix (PURE, no sklearn).

Asserts: deterministic columns, NaN preserved for unavailable features (never 0),
only closed+labeled rows included, flats dropped, win/loss → 1/0, time ordering,
pairs vs pead separation, and a round-trip through an in-memory TradeJournal.
"""

import math
import sys

import numpy as np

from analytics.trade_journal import TradeJournal
from ml.dataset import SanityPolicy, _is_trainable, build_matrix, feature_names, load_datasets

# Explicit policy mirroring committed defaults (order_min_price_usd=1.0,
# ml_max_plausible_return_pct=10.0, empty quarantine) — pure/no settings dep.
_POLICY = SanityPolicy(
    min_entry_price=1.0,
    max_abs_return=10.0,
    quarantine_tickers=frozenset(),
    quarantine_obs_ids=frozenset(),
)

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _pairs_obs(i, label, status="closed", z=2.0, rev_growth=0.1):
    return {
        "obs_id": f"p{i}",
        "strategy": "pairs",
        "status": status,
        "label": label,
        "opened_at": f"2026-01-{i:02d}T15:30:00+00:00",
        "closed_at": f"2026-01-{i + 2:02d}T21:00:00+00:00",
        "realized_return_pct": 0.01 if label == "win" else -0.01,
        "features": {
            "size_usd": 1000.0,
            "vix": 18.0,
            "yield_curve_spread": 0.2,
            "growth": rev_growth,
            "macro_confidence": 0.6,
            "regime": "risk_on",
            "side": "long",
            "z_score": z,
            "half_life": 5.0,
            "hedge_ratio": 1.1,
            "pairs_confidence": 0.7,
        },
    }


def _pead_obs(i, label, sentiment=None):
    return {
        "obs_id": f"e{i}",
        "strategy": "pead",
        "status": "closed",
        "label": label,
        "opened_at": f"2026-02-{i:02d}T15:30:00+00:00",
        "closed_at": f"2026-02-{i + 1:02d}T21:00:00+00:00",
        "realized_return_pct": 0.02 if label == "win" else -0.02,
        "features": {
            "size_usd": 800.0,
            "vix": 19.0,
            "yield_curve_spread": 0.1,
            "growth": 0.0,
            "macro_confidence": 0.5,
            "regime": "neutral",
            "side": "long",
            "earnings_surprise_pct": 0.3,
            "revenue_surprise_pct": None,  # unavailable → NaN
            "sentiment_score": sentiment,  # unavailable → NaN
            "pead_confidence": 0.6,
            "drift_direction": "long",
        },
    }


def test_columns_deterministic_and_shaped():
    obs = [_pairs_obs(i, "win" if i % 2 else "loss") for i in range(1, 7)]
    ds = build_matrix(obs, "pairs")
    ok = ds.feature_names == feature_names("pairs") and ds.X.shape == (6, len(ds.feature_names))
    # one-hot for regime/side present
    ok &= "regime=risk_on" in ds.feature_names and "side=long" in ds.feature_names
    check("columns_deterministic_and_shaped", ok, f"shape={ds.X.shape} d={len(ds.feature_names)}")


def test_null_features_preserved_as_nan():
    ds = build_matrix([_pead_obs(1, "win")], "pead")
    j = ds.feature_names.index("revenue_surprise_pct")
    k = ds.feature_names.index("sentiment_score")
    ok = math.isnan(ds.X[0, j]) and math.isnan(ds.X[0, k])
    # an available numeric is NOT nan
    e = ds.feature_names.index("earnings_surprise_pct")
    ok &= ds.X[0, e] == 0.3
    check(
        "null_features_preserved_as_nan", ok, f"rev={ds.X[0, j]} sent={ds.X[0, k]} eps={ds.X[0, e]}"
    )


def test_only_closed_labeled_rows_and_flats_dropped():
    obs = [
        _pairs_obs(1, "win"),
        _pairs_obs(2, "loss"),
        _pairs_obs(3, "win", status="open"),  # open → excluded
        _pairs_obs(4, "flat"),  # flat → dropped (default)
    ]
    ds = build_matrix(obs, "pairs")
    keep_flat = build_matrix(obs, "pairs", drop_flat=False)
    ok = ds.n == 2 and set(ds.y.tolist()) == {0, 1}
    ok &= keep_flat.n == 3  # flat now kept (as 0)
    check("only_closed_labeled_rows_and_flats_dropped", ok, f"n={ds.n} keep_flat_n={keep_flat.n}")


def test_rows_sorted_by_opened_at():
    obs = [_pairs_obs(5, "win"), _pairs_obs(1, "loss"), _pairs_obs(3, "win")]
    ds = build_matrix(obs, "pairs")
    ok = list(np.argsort(ds.t_open)) == list(range(ds.n))
    check("rows_sorted_by_opened_at", ok, f"t_open={[str(t)[:10] for t in ds.t_open]}")


def test_pairs_and_pead_separated():
    obs = [_pairs_obs(1, "win"), _pead_obs(2, "loss")]
    pairs = build_matrix(obs, "pairs")
    pead = build_matrix(obs, "pead")
    ok = pairs.n == 1 and pead.n == 1
    ok &= "drift_direction=skip" in pead.feature_names
    ok &= "z_score" in pairs.feature_names and "z_score" not in pead.feature_names
    check(
        "pairs_and_pead_separated",
        ok,
        f"pairs.d={len(pairs.feature_names)} pead.d={len(pead.feature_names)}",
    )


def test_load_datasets_roundtrip_through_journal():
    j = TradeJournal(db_path=":memory:")
    j.record_observation(
        {
            "run_date": "2026-01-01",
            "opened_at": "2026-01-01T15:30:00+00:00",
            "strategy": "pairs",
            "ticker": "NVDA-AMD",
            "pair_id": "NVDA-AMD",
            "side": "long",
            "size_usd": 1000.0,
            "regime": "risk_on",
            "features": _pairs_obs(1, "win")["features"],
        }
    )
    # close it out so it becomes a labeled training row
    j._close_observation(
        j.export_observations()[0]["obs_id"],
        entry_price=10.0,
        exit_price=11.0,
        realized_pnl=100.0,
        realized_return_pct=0.1,
        holding_days=2,
        label="win",
        exit_reason=None,
        closed_at="2026-01-03T21:00:00+00:00",
    )
    dsets = load_datasets(journal=j)
    ok = dsets["pairs"].n == 1 and dsets["pead"].n == 0 and dsets["pairs"].y[0] == 1
    check(
        "load_datasets_roundtrip_through_journal",
        ok,
        f"pairs.n={dsets['pairs'].n} pead.n={dsets['pead'].n}",
    )


# ── data-sanity filter (phantom/bad-data exclusion) ─────────────────────────────
def _pead_row(i, label="loss", side="long", entry_price=10.0, ret=-0.02, ticker="AAA"):
    """A CLOSED pead obs with the TOP-LEVEL outcome columns export_observations
    emits (side/entry_price/realized_return_pct/ticker) that _is_trainable reads."""
    row = _pead_obs(i, label)
    row.update(
        {"side": side, "entry_price": entry_price, "realized_return_pct": ret, "ticker": ticker}
    )
    return row


def _reason(row, policy=_POLICY):
    ok, why = _is_trainable(row, policy)
    return why if not ok else ""


def test_subfloor_entry_price_excluded():
    # Sub-$1 halted/delisted signature → excluded; a normal-priced sibling kept.
    bad = _pead_row(1, entry_price=0.03, ticker="BB")
    good = _pead_row(2, entry_price=10.0, ticker="AAA")
    ds = build_matrix([bad, good], "pead", policy=_POLICY)
    ok = ds.n == 1 and ds.obs_ids == ["e2"] and _reason(bad) == "subfloor_entry_price"
    check("subfloor_entry_price_excluded", ok, f"ids={ds.obs_ids} reason={_reason(bad)}")


def test_non_finite_return_excluded():
    none_ret = _pead_row(1, ret=None)
    inf_ret = _pead_row(2, ret=float("inf"))
    ds = build_matrix([none_ret, inf_ret, _pead_row(3, ret=-0.02)], "pead", policy=_POLICY)
    ok = ds.n == 1 and _reason(none_ret) == "non_finite_return"
    ok &= _reason(inf_ret) == "non_finite_return"
    check("non_finite_return_excluded", ok, f"n={ds.n}")


def test_impossible_long_loss_excluded_but_wipeout_retained():
    impossible = _pead_row(1, side="long", ret=-1.5)  # a cash long cannot lose >100%
    wipeout = _pead_row(2, side="long", ret=-1.0)  # exactly -100% is legitimate
    big_loss = _pead_row(3, side="long", ret=-0.6)  # -60% legit loss
    ds = build_matrix([impossible, wipeout, big_loss], "pead", policy=_POLICY)
    ok = ds.n == 2 and set(ds.obs_ids) == {"e2", "e3"}
    ok &= _reason(impossible) == "impossible_long_loss"
    ok &= _reason(wipeout) == "" and _reason(big_loss) == ""
    check("impossible_long_loss_excluded_but_wipeout_retained", ok, f"ids={ds.obs_ids}")


def test_short_bounds_side_aware():
    # A short can legitimately lose >100% (price rises) → RETAINED; it cannot gain
    # >100% (price floors at 0) → the +150% row is bad data → excluded.
    big_short_loss = _pead_row(1, side="short", ret=-1.5)  # legit
    impossible_gain = _pead_row(2, side="short", ret=1.5)  # impossible
    ds = build_matrix([big_short_loss, impossible_gain], "pead", policy=_POLICY)
    ok = ds.n == 1 and ds.obs_ids == ["e1"]
    ok &= _reason(big_short_loss) == "" and _reason(impossible_gain) == "impossible_short_gain"
    check("short_bounds_side_aware", ok, f"ids={ds.obs_ids} gain_reason={_reason(impossible_gain)}")


def test_implausible_magnitude_excluded():
    garbage = _pead_row(1, side="long", ret=15.0)  # +1500% > 1000% cap
    ds = build_matrix([garbage, _pead_row(2, ret=-0.02)], "pead", policy=_POLICY)
    ok = ds.n == 1 and _reason(garbage) == "implausible_magnitude"
    check("implausible_magnitude_excluded", ok, f"n={ds.n} reason={_reason(garbage)}")


def test_quarantine_excludes_ticker_and_obs_id():
    pol = SanityPolicy(1.0, 10.0, frozenset({"ZGN"}), frozenset({"e9"}))
    by_ticker = _pead_row(1, ticker="ZGN")
    by_obs = _pead_row(9, ticker="AAA")  # obs_id e9
    clean = _pead_row(2, ticker="AAA")
    ds = build_matrix([by_ticker, by_obs, clean], "pead", policy=pol)
    ok = ds.n == 1 and ds.obs_ids == ["e2"]
    ok &= _reason(by_ticker, pol) == "quarantined" and _reason(by_obs, pol) == "quarantined"
    check("quarantine_excludes_ticker_and_obs_id", ok, f"ids={ds.obs_ids}")


def test_filter_deterministic_and_idempotent():
    row = _pead_row(1, entry_price=0.5)
    first = _is_trainable(row, _POLICY)
    second = _is_trainable(dict(row), _POLICY)
    ok = first == second == (False, "subfloor_entry_price")
    # building twice yields identical obs_ids (no hidden state)
    a = build_matrix([row, _pead_row(2)], "pead", policy=_POLICY).obs_ids
    b = build_matrix([row, _pead_row(2)], "pead", policy=_POLICY).obs_ids
    ok &= a == b == ["e2"]
    check("filter_deterministic_and_idempotent", ok, f"first={first} a={a} b={b}")


def test_pairs_unaffected_by_side_bounds():
    # Pairs have no single entry_price and combined returns → side bounds N/A; a
    # normal pair loss is retained, only non-finite / magnitude / quarantine bite.
    p = _pairs_obs(1, "loss")
    p["realized_return_pct"] = -0.5  # a real, in-band pair loss
    ds = build_matrix([p], "pairs", policy=_POLICY)
    check("pairs_unaffected_by_side_bounds", ds.n == 1, f"n={ds.n}")


def test_default_policy_keeps_legacy_rows():
    # With no explicit policy (resolves committed config defaults), the existing
    # small-return pairs rows must all survive — preserves behavior.
    obs = [_pairs_obs(i, "win" if i % 2 else "loss") for i in range(1, 7)]
    ds = build_matrix(obs, "pairs")
    check("default_policy_keeps_legacy_rows", ds.n == 6, f"n={ds.n}")


if __name__ == "__main__":
    test_columns_deterministic_and_shaped()
    test_null_features_preserved_as_nan()
    test_only_closed_labeled_rows_and_flats_dropped()
    test_rows_sorted_by_opened_at()
    test_pairs_and_pead_separated()
    test_load_datasets_roundtrip_through_journal()
    test_subfloor_entry_price_excluded()
    test_non_finite_return_excluded()
    test_impossible_long_loss_excluded_but_wipeout_retained()
    test_short_bounds_side_aware()
    test_implausible_magnitude_excluded()
    test_quarantine_excludes_ticker_and_obs_id()
    test_filter_deterministic_and_idempotent()
    test_pairs_unaffected_by_side_bounds()
    test_default_policy_keeps_legacy_rows()
    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} dataset checks passed")
    sys.exit(0 if passed == len(results) else 1)
