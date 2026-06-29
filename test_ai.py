"""
test_ai.py — AI feature layer tests (network-free).

A1: FeatureSet schema + builder. A2: provider registry. A4: inert providers.
"""
import json
import sys

import numpy as np

from ai.features import build_feature_set, FeatureSet

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def _sample():
    return dict(
        pairs_signals=[{"pair": ("GS", "MS"), "z_score": np.float64(-2.5),
                        "hedge_ratio": 1.3, "half_life": 5.0, "side": "long",
                        "confidence": 0.8}],
        pead_signals=[{"ticker": "NVDA", "earnings_surprise_pct": 0.2,
                       "revenue_surprise_pct": 0.08, "sentiment_score": 0.4,
                       "confidence": 0.9, "drift_direction": "long"}],
        macro_regime={"regime": "risk_on", "vix": 15.0, "yield_curve_spread": 0.4,
                      "pmi": 52.0, "confidence": 0.8},
        risk_check={"passed": True, "var_95": 1234.5, "max_drawdown": 0.04,
                    "gross_exposure": 24000.0, "net_exposure": 4000.0},
    )


def test_feature_set_shape_and_native():
    fs = build_feature_set(**_sample())
    d = fs.to_dict()
    has_ns = all(k in d for k in FeatureSet.NAMESPACES)
    optional_none = all(d[o] is None for o in FeatureSet.OPTIONAL)
    # numpy scalar must have been coerced to native float
    z = d["technical"]["pairs"][0]["z_score"]
    native = type(z) is float and abs(z + 2.5) < 1e-9
    json_ok = True
    try:
        json.dumps(d)
    except (TypeError, ValueError):
        json_ok = False
    check("feature_set_shape_and_native",
          has_ns and optional_none and native and json_ok,
          f"blocks={fs.available_blocks()} z={z}")


def test_optional_blocks_filled():
    fs = build_feature_set(**_sample(),
                           optional_blocks={"sentiment": {"NVDA": 0.5}})
    ok = (fs.sentiment == {"NVDA": 0.5}
          and "sentiment" in fs.available_blocks()
          and set(fs.unavailable_blocks()) == {"options", "insider"})
    check("optional_blocks_filled", ok, f"avail={fs.available_blocks()}")


def test_empty_inputs_no_fabrication():
    fs = build_feature_set()  # nothing provided
    d = fs.to_dict()
    ok = (d["technical"]["pairs"] == [] and d["event"]["pead"] == []
          and d["macro"]["regime"] is None and d["risk"]["passed"] is None
          and d["fundamental"] == {} and fs.unavailable_blocks() == ["sentiment", "options", "insider"])
    check("empty_inputs_no_fabrication", ok, f"risk={d['risk']}")


if __name__ == "__main__":
    test_feature_set_shape_and_native()
    test_optional_blocks_filled()
    test_empty_inputs_no_fabrication()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} ai checks passed")
    sys.exit(0 if passed == len(results) else 1)
