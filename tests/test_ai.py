"""
test_ai.py — AI feature layer tests (network-free).

A1: FeatureSet schema + builder. A2: provider registry. A4: inert providers.
"""

import json
import sys

import numpy as np

from ai.features import FeatureSet, build_feature_set
from ai.providers import FeatureProvider, FeatureProviderRegistry, get_feature_registry

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


def _sample():
    return dict(
        pairs_signals=[
            {
                "pair": ("GS", "MS"),
                "z_score": np.float64(-2.5),
                "hedge_ratio": 1.3,
                "half_life": 5.0,
                "side": "long",
                "confidence": 0.8,
            }
        ],
        pead_signals=[
            {
                "ticker": "NVDA",
                "earnings_surprise_pct": 0.2,
                "revenue_surprise_pct": 0.08,
                "sentiment_score": 0.4,
                "confidence": 0.9,
                "drift_direction": "long",
            }
        ],
        macro_regime={
            "regime": "risk_on",
            "vix": 15.0,
            "yield_curve_spread": 0.4,
            "growth": 0.3,
            "confidence": 0.8,
        },
        risk_check={
            "passed": True,
            "var_95": 1234.5,
            "max_drawdown": 0.04,
            "gross_exposure": 24000.0,
            "net_exposure": 4000.0,
        },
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
    check(
        "feature_set_shape_and_native",
        has_ns and optional_none and native and json_ok,
        f"blocks={fs.available_blocks()} z={z}",
    )


def test_optional_blocks_filled():
    fs = build_feature_set(**_sample(), optional_blocks={"sentiment": {"NVDA": 0.5}})
    ok = (
        fs.sentiment == {"NVDA": 0.5}
        and "sentiment" in fs.available_blocks()
        and set(fs.unavailable_blocks()) == {"options", "insider"}
    )
    check("optional_blocks_filled", ok, f"avail={fs.available_blocks()}")


def test_empty_inputs_no_fabrication():
    fs = build_feature_set()  # nothing provided
    d = fs.to_dict()
    ok = (
        d["technical"]["pairs"] == []
        and d["event"]["pead"] == []
        and d["macro"]["regime"] is None
        and d["risk"]["passed"] is None
        and d["fundamental"] == {}
        and fs.unavailable_blocks() == ["sentiment", "options", "insider"]
    )
    check("empty_inputs_no_fabrication", ok, f"risk={d['risk']}")


class _FakeProvider:
    def __init__(self, name, slot, ok, block):
        self.name, self.slot, self._ok, self._block = name, slot, ok, block

    def available(self):
        return self._ok

    def features_for(self, ctx):
        return self._block


def test_registry_aggregates_only_available():
    reg = FeatureProviderRegistry()
    reg.register(_FakeProvider("s", "sentiment", True, {"NVDA": 0.5}))
    reg.register(_FakeProvider("o", "options", False, {"iv": 0.3}))  # unavailable → omitted
    reg.register(_FakeProvider("i", "insider", True, None))  # available but no block → omitted
    blocks = reg.aggregate({})
    ok = blocks == {"sentiment": {"NVDA": 0.5}}
    # and it composes with the builder
    fs = build_feature_set(optional_blocks=blocks)
    compose_ok = fs.sentiment == {"NVDA": 0.5} and fs.options is None and fs.insider is None
    check("registry_aggregates_only_available", ok and compose_ok, f"blocks={blocks}")


def test_registry_skips_broken_provider():
    class Broken:
        name, slot = "bad", "sentiment"

        def available(self):
            return True

        def features_for(self, ctx):
            raise RuntimeError("boom")

    reg = FeatureProviderRegistry()
    reg.register(Broken())
    reg.register(_FakeProvider("o", "options", True, {"iv": 0.2}))
    blocks = reg.aggregate({})
    check("registry_skips_broken_provider", blocks == {"options": {"iv": 0.2}}, f"blocks={blocks}")


def test_registry_rejects_bad_slot():
    reg = FeatureProviderRegistry()
    try:
        reg.register(_FakeProvider("x", "not_a_slot", True, {}))
        ok = False
    except ValueError:
        ok = True
    check("registry_rejects_bad_slot", ok)


def test_builtin_providers_inert():
    reg = get_feature_registry()
    by_slot = {p.slot: p for p in reg.providers()}
    # all three inert providers registered, conform to the Protocol, unavailable
    have_all = set(by_slot) == {"sentiment", "options", "insider"}
    conform = all(isinstance(p, FeatureProvider) for p in reg.providers())
    all_unavailable = all(not p.available() for p in reg.providers())
    # → registry yields no fabricated blocks
    aggregate_empty = reg.aggregate({"tickers": ["NVDA"]}) == {}
    # and each documents an intended real source
    documented = all(getattr(type(p), "SOURCE", "") for p in reg.providers())
    check(
        "builtin_providers_inert",
        have_all and conform and all_unavailable and aggregate_empty and documented,
        f"slots={sorted(by_slot)} available={[p.available() for p in reg.providers()]}",
    )


def test_inert_provider_never_fabricates():
    # options/insider remain inert: refuse rather than invent values.
    from ai.providers.insider import InsiderFeatureProvider
    from ai.providers.options import OptionsFeatureProvider

    raised = 0
    for cls in (OptionsFeatureProvider, InsiderFeatureProvider):
        p = cls()
        try:
            p.features_for({"tickers": ["NVDA"]})
        except NotImplementedError:
            raised += 1
        assert not p.available()
    check("inert_provider_never_fabricates", raised == 2, f"raised={raised}/2")


# ── Sentiment provider (LLM backend) ──────────────────────────────────────────
class _FakeMD:
    def get_news(self, ticker, limit=10):
        return [{"title": f"{ticker} beats earnings"}]


def _toggle_sentiment(enabled: bool, backend: str = "llm"):
    import os

    from config.settings import reload_settings

    if enabled:
        os.environ["FEATURE_SENTIMENT_ENABLED"] = "true"
    else:
        os.environ.pop("FEATURE_SENTIMENT_ENABLED", None)
    os.environ["SENTIMENT_BACKEND"] = backend
    return reload_settings()


def _restore_sentiment():
    import os

    from config.settings import reload_settings

    os.environ.pop("FEATURE_SENTIMENT_ENABLED", None)
    os.environ.pop("SENTIMENT_BACKEND", None)
    reload_settings()


def test_sentiment_available_gating():
    from ai.providers.sentiment import SentimentFeatureProvider

    p = SentimentFeatureProvider()
    try:
        _toggle_sentiment(False)
        off = p.available()
        _toggle_sentiment(True, backend="llm")
        on = p.available()
        _toggle_sentiment(True, backend="finbert")  # backend not wired here
        finbert = p.available()
    finally:
        _restore_sentiment()
    check(
        "sentiment_available_gating",
        (not off) and on and (not finbert),
        f"off={off} on={on} finbert={finbert}",
    )


def test_sentiment_features_for_scores_tickers():
    import ai.news_sentiment as ns
    from ai.providers.sentiment import SentimentFeatureProvider

    saved = ns.score_news
    ns.score_news = lambda news, **k: 0.5  # deterministic, no LLM
    try:
        _toggle_sentiment(True)
        p = SentimentFeatureProvider()
        block = p.features_for(
            {
                "pead_signals": [{"ticker": "BB"}],
                "pairs_signals": [{"pair": ("GS", "MS")}],
                "market_data": _FakeMD(),
            }
        )
    finally:
        ns.score_news = saved
        _restore_sentiment()
    ok = block == {"BB": 0.5, "GS": 0.5, "MS": 0.5} and all(
        type(v) is float for v in block.values()
    )
    check("sentiment_features_for_scores_tickers", ok, f"block={block}")


def test_registry_includes_sentiment_when_enabled():
    import ai.news_sentiment as ns

    saved = ns.score_news
    ns.score_news = lambda news, **k: -0.3
    try:
        _toggle_sentiment(True)
        blocks = get_feature_registry().aggregate(
            {"pead_signals": [{"ticker": "BB"}], "market_data": _FakeMD()}
        )
    finally:
        ns.score_news = saved
        _restore_sentiment()
    ok = "sentiment" in blocks and blocks["sentiment"] == {"BB": -0.3}
    check("registry_includes_sentiment_when_enabled", ok, f"blocks={blocks}")


def test_sentiment_no_tickers_returns_none():
    from ai.providers.sentiment import SentimentFeatureProvider

    try:
        _toggle_sentiment(True)
        out = SentimentFeatureProvider().features_for({"market_data": _FakeMD()})
    finally:
        _restore_sentiment()
    check("sentiment_no_tickers_returns_none", out is None, f"out={out}")


if __name__ == "__main__":
    test_feature_set_shape_and_native()
    test_optional_blocks_filled()
    test_empty_inputs_no_fabrication()
    test_registry_aggregates_only_available()
    test_registry_skips_broken_provider()
    test_registry_rejects_bad_slot()
    test_builtin_providers_inert()
    test_inert_provider_never_fabricates()
    test_sentiment_available_gating()
    test_sentiment_features_for_scores_tickers()
    test_registry_includes_sentiment_when_enabled()
    test_sentiment_no_tickers_returns_none()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} ai checks passed")
    sys.exit(0 if passed == len(results) else 1)
