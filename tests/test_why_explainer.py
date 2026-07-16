"""
test_why_explainer.py — /why report builder, network-free with fake explain_fn.
"""

import sys

from agents.why_explainer import NO_BRIEF, build_why_report, llm_explain

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


MACRO = {
    "regime": "neutral",
    "vix": 18.2,
    "yield_curve_spread": 0.35,
    "growth": 0.12,
    "confidence": 0.5,
}
PAIRS = [
    {
        "pair": ("NVDA", "AMD"),
        "hedge_ratio": 0.36,
        "z_score": -2.31,
        "half_life": 12.0,
        "side": "long",
        "confidence": 0.7,
    }
]
PEAD = [
    {
        "ticker": "BB",
        "earnings_surprise_pct": 0.142,
        "revenue_surprise_pct": 0.031,
        "sentiment_score": 0.42,
        "drift_direction": "long",
        "confidence": 0.8,
        "catalyst_date": "2026-06-29",
    }
]
PORTFOLIO = [
    {
        "ticker": "NVDA",
        "side": "long",
        "strategy": "pairs",
        "size_usd": 9950.0,
        "pair_id": "NVDA-AMD",
        "leg": "a",
    },
    {
        "ticker": "AMD",
        "side": "short",
        "strategy": "pairs",
        "size_usd": 9720.0,
        "pair_id": "NVDA-AMD",
        "leg": "b",
    },
    {"ticker": "BB", "side": "long", "strategy": "pead", "size_usd": 10000.0},
]


def _fake_explain(items):
    # one sentence per id, echoing the id so we can assert mapping
    return {it["id"]: f"Rationale for {it['id']}." for it in items}


def test_report_maps_and_renders_numbers():
    rep = build_why_report(PORTFOLIO, PAIRS, PEAD, MACRO, _fake_explain, run_label="run-2026-06-30")
    ok = (
        "🔍 Why — run-2026-06-30" in rep
        and "Regime: NEUTRAL (VIX 18.2 | 10Y-2Y +0.35% | growth +0.12)" in rep
        # pairs legs both show the SAME pair stats
        and rep.count("z=-2.31 | half-life 12d | hedge 0.36 | cointegrated (p<0.05)") == 2
        and "⬆ NVDA long $9,950 [pairs NVDA-AMD]" in rep
        and "⬇ AMD short $9,720 [pairs NVDA-AMD]" in rep
        # PEAD mapped by ticker, exact numbers
        and "⬆ BB long $10,000 [pead]" in rep
        and "EPS surprise +14.2% | rev surprise +3.1% | sentiment +0.42 | catalyst 2026-06-29"
        in rep
        # LLM sentences present
        and "→ Rationale for NVDA." in rep
        and "→ Rationale for BB." in rep
    )
    check("report_maps_and_renders_numbers", ok, rep.replace("\n", " ⏎ ")[:200])


def test_gp_signal_renders_its_own_figures():
    # A gp factor signal carries its rationale ON the signal (no pead/pairs source list
    # to join). /why must render that line + let the LLM narrate it -- NOT an empty
    # "no figures" fallback.
    gp_port = [
        {
            "ticker": "TARS",
            "side": "long",
            "strategy": "gp",
            "size_usd": 2000.0,
            "figures": "top-quintile gross profitability (GP 0.42, Health Care)",
        },
        {
            "ticker": "RIOT",
            "side": "short",
            "strategy": "gp",
            "size_usd": 2000.0,
            "figures": "bottom-quintile gross profitability (GP -0.05, Financials)",
        },
    ]
    rep = build_why_report(gp_port, [], [], MACRO, _fake_explain, run_label="run-gp")
    ok = (
        "⬆ TARS long $2,000 [gp]" in rep
        and "top-quintile gross profitability (GP 0.42, Health Care)" in rep
        and "⬇ RIOT short $2,000 [gp]" in rep
        and "bottom-quintile gross profitability (GP -0.05, Financials)" in rep
        and "→ Rationale for TARS." in rep  # LLM narrates the now-nonempty figures
    )
    check("gp_signal_renders_its_own_figures", ok, rep.replace("\n", " ⏎ ")[:220])


def test_llm_error_falls_back_to_numbers_only():
    def boom(items):
        raise RuntimeError("LLM down")

    rep = build_why_report(PORTFOLIO, PAIRS, PEAD, MACRO, boom)
    ok = (
        "→" not in rep  # no sentences
        and "z=-2.31 | half-life 12d | hedge 0.36" in rep  # numbers still there
        and "EPS surprise +14.2%" in rep
    )
    check("llm_error_falls_back_to_numbers_only", ok, "no exception, numbers-only")


def test_partial_sentences_render_available_only():
    rep = build_why_report(
        PORTFOLIO, PAIRS, PEAD, MACRO, explain_fn=lambda items: {"NVDA": "Only NVDA explained."}
    )
    ok = rep.count("→") == 1 and "→ Only NVDA explained." in rep
    check("partial_sentences_render_available_only", ok)


def test_pead_unavailable_shows_na_not_zero():
    # revenue + sentiment genuinely unavailable (None) must render "n/a", not 0.
    pead = [
        {
            "ticker": "BB",
            "earnings_surprise_pct": 0.142,
            "revenue_surprise_pct": None,
            "sentiment_score": None,
            "drift_direction": "long",
            "confidence": 0.8,
            "catalyst_date": "2026-06-29",
        }
    ]
    portfolio = [{"ticker": "BB", "side": "long", "strategy": "pead", "size_usd": 10000.0}]
    rep = build_why_report(portfolio, [], pead, MACRO, _fake_explain)
    ok = (
        "EPS surprise +14.2% | rev surprise n/a | sentiment n/a | catalyst 2026-06-29" in rep
        and "+0.0%" not in rep
        and "+0.00" not in rep
    )
    check("pead_unavailable_shows_na_not_zero", ok, rep.replace("\n", " ⏎ "))


def test_no_positions_returns_no_brief():
    rep = build_why_report([], PAIRS, PEAD, MACRO, _fake_explain)
    check("no_positions_returns_no_brief", rep == NO_BRIEF, f"rep={rep!r}")


def test_llm_explain_uses_injected_chat_and_parses_json():
    calls = {}

    def fake_chat(**kwargs):
        calls.update(kwargs)
        return '{"NVDA": "cheap leg of a reverting spread"}'

    out = llm_explain([{"id": "NVDA", "side": "long", "figures": "z=-2.31"}], chat_fn=fake_chat)
    ok = (
        out == {"NVDA": "cheap leg of a reverting spread"}
        and calls["backend"] == "deepseek-chat"
        and calls["json_mode"] is True
    )
    check("llm_explain_uses_injected_chat", ok, f"out={out}")


def test_llm_explain_returns_empty_on_bad_json():
    out = llm_explain(
        [{"id": "X", "side": "long", "figures": "z=0"}], chat_fn=lambda **k: "not json"
    )
    check("llm_explain_returns_empty_on_bad_json", out == {}, f"out={out}")


def test_chunk_preserves_and_bounds():
    from connectors.telegram_connector import _chunk

    text = "\n".join(f"line-{i}" for i in range(2000))
    parts = _chunk(text, limit=4000)
    ok = len(parts) > 1 and all(len(p) <= 4000 for p in parts) and "\n".join(parts) == text
    check("chunk_preserves_and_bounds", ok, f"parts={len(parts)}")


if __name__ == "__main__":
    test_report_maps_and_renders_numbers()
    test_gp_signal_renders_its_own_figures()
    test_llm_error_falls_back_to_numbers_only()
    test_partial_sentences_render_available_only()
    test_pead_unavailable_shows_na_not_zero()
    test_no_positions_returns_no_brief()
    test_llm_explain_uses_injected_chat_and_parses_json()
    test_llm_explain_returns_empty_on_bad_json()
    test_chunk_preserves_and_bounds()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} why-explainer checks passed")
    sys.exit(0 if passed == len(results) else 1)
