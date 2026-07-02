"""
test_strategy_layer.py — unit tests for the improved strategy layer.

No network, no API keys. Covers:
  1. Pairs: emits a true stat-arb signal (hedge_ratio + half_life + spread side).
  2. Portfolio: a pair becomes TWO opposite, equal-notional legs (dollar-neutral)
     sharing a pair_id, each within the 10% cap.
  3. Risk: a two-leg pair counts as ONE position (per-strategy cap not tripped).
  4. PEAD: revenue surprise is blended in; large-cap clean beat signals long.
  5. PEAD: fundamental filters drop a micro-cap; EPS/revenue conflict is dropped.
  6. PEAD: missing fundamentals/revenue degrade gracefully (still signals).

Run:  python test_strategy_layer.py   (exit 0 = all pass)
"""

import sys

import strategies.pairs_trading as pairs
import strategies.pead_strategy as pead
from agents.portfolio_agent import _build_pair_positions
from risk.rule_engine import _count_positions

# Capture the genuine sentiment function at import (other test modules rebind the
# module attribute to a stub) so the real backend path can be exercised below.
_REAL_GET_SENTIMENT = pead._get_sentiment

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    assert ok, f"{name}: {detail}"


# ── Fakes ─────────────────────────────────────────────────────────────────────
class FakeMD:
    """Cointegrated-ish pair: A ~ 2*B with a divergence at the end, so |z| is large."""

    def __init__(self, earnings=None, fundamentals=None):
        self._earnings = earnings or []
        self._fundamentals = fundamentals or {}

    def get_closes(self, ticker, lookback_days=60):
        base = [100.0 + i * 0.1 for i in range(lookback_days)]
        if ticker == "AAA":  # leg A: 2x leg B, then spikes down at the end
            series = [2.0 * x for x in base]
            series[-1] = series[-1] - 8.0
            return series
        return base  # leg B

    def get_recent_earnings(self, lookback_days):
        return list(self._earnings)

    def get_fundamentals(self, ticker):
        return dict(self._fundamentals)


# ── 1. Pairs signal shape ─────────────────────────────────────────────────────
def test_pairs_signal():
    pairs.CANDIDATE_PAIRS = [("AAA", "BBB")]
    pairs._is_cointegrated = lambda a, b, p_threshold=0.05: True  # deterministic
    # FakeMD makes |z| intentionally large; raise z_stop so the shape check still
    # produces a signal (the z_stop entry cap is exercised in test_pairs_z_stop).
    sigs = pairs.run_pairs_strategy(
        regime="risk_on", z_entry=1.0, z_stop=100.0, market_data=FakeMD()
    )
    ok = (
        len(sigs) == 1
        and sigs[0]["pair"] == ("AAA", "BBB")
        and "hedge_ratio" in sigs[0]
        and isinstance(sigs[0]["hedge_ratio"], float)
        and "half_life" in sigs[0]
        and sigs[0]["side"] in ("long", "short")
        and 0.0 <= sigs[0]["confidence"] <= 1.0
        # all numerics native floats (serde-safe for the checkpointer)
        and all(
            isinstance(sigs[0][k], float)
            for k in ("hedge_ratio", "z_score", "half_life", "confidence")
        )
    )
    check("pairs_signal_shape", ok, f"signal={sigs[0] if sigs else None}")


def test_pairs_z_stop_skips_blown_out_entry():
    # Risk overlay: FakeMD's spread is blown out (|z| ≈ 7.7) — a z_stop of 3.5 must
    # SKIP the entry (not a clean mean-reversion setup), so no signal is produced.
    pairs.CANDIDATE_PAIRS = [("AAA", "BBB")]
    pairs._is_cointegrated = lambda a, b, p_threshold=0.05: True
    sigs = pairs.run_pairs_strategy(regime="risk_on", z_entry=1.0, z_stop=3.5, market_data=FakeMD())
    check("pairs_z_stop_skips_blown_out_entry", sigs == [], f"n={len(sigs)}")


# ── 2. Two-leg dollar-neutral expansion ───────────────────────────────────────
def test_two_leg_expansion():
    sig = {
        "pair": ("GS", "MS"),
        "hedge_ratio": 1.3,
        "z_score": -2.5,
        "half_life": 5.0,
        "side": "long",
        "confidence": 0.8,
    }
    legs = _build_pair_positions([sig], capital_usd=100_000.0, gross_cap=1.20)
    by_ticker = {l["ticker"]: l for l in legs}
    ok = (
        len(legs) == 2
        and {l["pair_id"] for l in legs} == {"GS-MS"}
        and by_ticker["GS"]["side"] == "long"
        and by_ticker["MS"]["side"] == "short"  # long spread
        and abs(by_ticker["GS"]["size_usd"] - by_ticker["MS"]["size_usd"]) < 1e-6  # dollar-neutral
        and all(l["size_usd"] <= 100_000.0 * 0.10 + 1e-6 for l in legs)  # 10% cap
        and {l["leg"] for l in legs} == {"a", "b"}
    )
    check(
        "two_leg_dollar_neutral",
        ok,
        f"legs={[(l['ticker'], l['side'], l['size_usd']) for l in legs]}",
    )


# ── 3. Pair counts as one position for the risk cap ───────────────────────────
def test_pair_counts_as_one():
    legs = [
        {"ticker": "GS", "side": "long", "strategy": "pairs", "size_usd": 5000, "pair_id": "GS-MS"},
        {
            "ticker": "MS",
            "side": "short",
            "strategy": "pairs",
            "size_usd": 5000,
            "pair_id": "GS-MS",
        },
        {
            "ticker": "JPM",
            "side": "long",
            "strategy": "pairs",
            "size_usd": 5000,
            "pair_id": "JPM-BAC",
        },
        {
            "ticker": "BAC",
            "side": "short",
            "strategy": "pairs",
            "size_usd": 5000,
            "pair_id": "JPM-BAC",
        },
        {"ticker": "NVDA", "side": "long", "strategy": "pead", "size_usd": 4000},
    ]
    counts = _count_positions(legs)
    check(
        "pair_counts_as_one",
        counts["pairs"] == 2 and counts["pead"] == 1,
        f"counts={dict(counts)} (expected pairs=2 from 4 legs, pead=1)",
    )


# ── 4. PEAD blends revenue surprise; large-cap clean beat → long ──────────────
def test_pead_revenue_and_quality():
    md = FakeMD(
        earnings=[
            {
                "ticker": "NVDA",
                "actual_eps": 1.2,
                "consensus_eps": 1.0,
                "revenue_actual": 26.0e9,
                "revenue_estimate": 24.0e9,
                "report_date": "2026-06-28",
                "transcript_snippet": "great quarter",
            }
        ],
        fundamentals={"market_cap": 2.5e12, "profit_margin": 0.5, "pe_ratio": 60.0},
    )
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md)
    ok = (
        len(sigs) == 1
        and sigs[0]["drift_direction"] == "long"
        and sigs[0]["revenue_surprise_pct"] > 0  # revenue surprise computed
        and sigs[0]["earnings_surprise_pct"] > 0
        and 0.0 <= sigs[0]["confidence"] <= 1.0
    )
    check("pead_revenue_blended", ok, f"signal={sigs[0] if sigs else None}")


# ── 5a. Fundamental filter: micro-cap dropped ─────────────────────────────────
def test_pead_microcap_filtered():
    md = FakeMD(
        earnings=[
            {
                "ticker": "TINY",
                "actual_eps": 1.2,
                "consensus_eps": 1.0,
                "report_date": "2026-06-28",
                "transcript_snippet": "ok",
            }
        ],
        fundamentals={"market_cap": 5.0e8},  # $500M < $2B floor
    )
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md)
    check("pead_microcap_filtered", len(sigs) == 0, f"signals={len(sigs)} (expected 0)")


# ── 5b. Fundamental filter: EPS beat + revenue miss conflict dropped ──────────
def test_pead_conflict_filtered():
    md = FakeMD(
        earnings=[
            {
                "ticker": "MIXED",
                "actual_eps": 1.2,
                "consensus_eps": 1.0,  # EPS +20%
                "revenue_actual": 22.0e9,
                "revenue_estimate": 24.0e9,  # rev -8%
                "report_date": "2026-06-28",
                "transcript_snippet": "mixed",
            }
        ],
        fundamentals={"market_cap": 1.0e11},
    )
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md)
    check("pead_conflict_filtered", len(sigs) == 0, f"signals={len(sigs)} (expected 0)")


# ── 6. Graceful degradation: no revenue, no fundamentals method ───────────────
def test_pead_graceful_missing_data():
    class BareMD:
        def get_recent_earnings(self, lookback_days):
            return [
                {
                    "ticker": "META",
                    "actual_eps": 1.5,
                    "consensus_eps": 1.0,
                    "report_date": "2026-06-28",
                    "transcript_snippet": "solid",
                }
            ]

        # NOTE: no get_fundamentals method at all

    pead._get_sentiment = lambda t, txt, md=None: 0.3
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=BareMD(), today="2026-06-30")
    # revenue unavailable is now None (NOT a misleading 0.0)
    ok = (
        len(sigs) == 1
        and sigs[0]["revenue_surprise_pct"] is None
        and sigs[0]["drift_direction"] == "long"
    )
    check("pead_graceful_missing_data", ok, f"signal={sigs[0] if sigs else None}")


# ── 7. Data-quality hardening (phantom surprises, plausibility, dates) ─────────
def _earn(ticker, actual, consensus, report_date="2026-06-28", snippet="x"):
    return {
        "ticker": ticker,
        "actual_eps": actual,
        "consensus_eps": consensus,
        "report_date": report_date,
        "transcript_snippet": snippet,
    }


def test_pead_zero_actual_placeholder_skipped():
    # EODHD 'not reported' placeholder: actual=0 with non-zero consensus → NO phantom short.
    md = FakeMD(earnings=[_earn("ZGN", 0, 0.26)], fundamentals={"market_cap": 5e9})
    pead._get_sentiment = lambda t, txt, md=None: 0.0
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    check("pead_zero_actual_placeholder_skipped", sigs == [], f"sigs={sigs}")


def test_pead_null_actual_skipped():
    md = FakeMD(earnings=[_earn("AVAV", None, 1.0)], fundamentals={"market_cap": 5e9})
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    check("pead_null_actual_skipped", sigs == [], f"sigs={sigs}")


def test_pead_implausible_surprise_skipped():
    # |surprise| = |(5-1)/1| = 4.0 > PEAD_MAX_ABS_SURPRISE (1.0) → data artifact, skip.
    md = FakeMD(earnings=[_earn("WILD", 5.0, 1.0)], fundamentals={"market_cap": 5e9})
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    check("pead_implausible_surprise_skipped", sigs == [], f"sigs={sigs}")


def test_pead_future_report_date_skipped():
    # Valid surprise but the report hasn't happened yet (strictly-future date).
    md = FakeMD(
        earnings=[_earn("LATER", 1.2, 1.0, report_date="2026-07-01")],
        fundamentals={"market_cap": 5e9},
    )
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    check("pead_future_report_date_skipped", sigs == [], f"sigs={sigs}")


def test_pead_valid_surprise_emits():
    md = FakeMD(earnings=[_earn("AAPL", 1.2, 1.0)], fundamentals={"market_cap": 3e12})
    pead._get_sentiment = lambda t, txt, md=None: 0.4
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    ok = (
        len(sigs) == 1
        and sigs[0]["earnings_surprise_pct"] > 0
        and sigs[0]["drift_direction"] == "long"
    )
    check("pead_valid_surprise_emits", ok, f"sigs={sigs}")


def test_pead_sentiment_unavailable_is_none():
    # Larger EPS surprise so the EPS-only signal still clears the threshold.
    md = FakeMD(earnings=[_earn("AAPL", 1.5, 1.0)], fundamentals={"market_cap": 3e12})
    pead._get_sentiment = lambda t, txt, md=None: None  # FinBERT not deployed → unavailable
    sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    ok = (
        len(sigs) == 1
        and sigs[0]["sentiment_score"] is None
        and sigs[0]["revenue_surprise_pct"] is None
    )
    check("pead_sentiment_unavailable_is_none", ok, f"signal={sigs[0] if sigs else None}")


class _NewsMD(FakeMD):
    """FakeMD + a get_news endpoint for the LLM sentiment backend."""

    def get_news(self, ticker, limit=10):
        return [{"title": f"{ticker} crushes earnings, raises guidance"}]


def test_pead_real_sentiment_llm_backend():
    # FEATURE_SENTIMENT_ENABLED + llm backend → PEAD picks up a real sentiment_score
    # through the shared scorer (score_news monkeypatched — no network).
    import os

    import ai.news_sentiment as ns
    from config.settings import reload_settings

    saved_get, saved_score = pead._get_sentiment, ns.score_news
    pead._get_sentiment = _REAL_GET_SENTIMENT  # exercise the genuine backend switch
    ns.score_news = lambda news, **k: 0.5
    os.environ["FEATURE_SENTIMENT_ENABLED"] = "true"
    os.environ["SENTIMENT_BACKEND"] = "llm"
    reload_settings()
    try:
        md = _NewsMD(earnings=[_earn("AAPL", 1.2, 1.0)], fundamentals={"market_cap": 3e12})
        sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    finally:
        pead._get_sentiment, ns.score_news = saved_get, saved_score
        os.environ.pop("FEATURE_SENTIMENT_ENABLED", None)
        os.environ.pop("SENTIMENT_BACKEND", None)
        reload_settings()
    ok = (
        len(sigs) == 1
        and sigs[0]["sentiment_score"] == 0.5
        and type(sigs[0]["sentiment_score"]) is float
    )
    check("pead_real_sentiment_llm_backend", ok, f"signal={sigs[0] if sigs else None}")


def test_pead_sentiment_inert_when_flag_off():
    # Flag off (default) → sentiment is None and the news endpoint is never touched,
    # preserving today's EPS-only behavior. EPS surprise alone clears the threshold.
    from config.settings import reload_settings

    class _BoomMD(FakeMD):
        def get_news(self, ticker, limit=10):
            raise AssertionError("get_news must not be called when sentiment is disabled")

    saved_get = pead._get_sentiment
    pead._get_sentiment = _REAL_GET_SENTIMENT
    reload_settings()  # defaults: FEATURE_SENTIMENT_ENABLED unset → False
    try:
        md = _BoomMD(earnings=[_earn("AAPL", 1.5, 1.0)], fundamentals={"market_cap": 3e12})
        sigs = pead.run_pead_strategy(regime="risk_on", market_data=md, today="2026-06-30")
    finally:
        pead._get_sentiment = saved_get
        reload_settings()
    ok = len(sigs) == 1 and sigs[0]["sentiment_score"] is None
    check("pead_sentiment_inert_when_flag_off", ok, f"signal={sigs[0] if sigs else None}")


# ── Pairs sizing policy (Task 5 decision) ─────────────────────────────────────
def test_pairs_sizing_dollar_neutral_ignores_beta():
    # DECISION: pair legs are dollar-neutral (equal notional), independent of the
    # hedge ratio. Two pairs with very different betas must still yield equal
    # legs, and beta must still be carried on each leg for transparency.
    sigs = [
        {
            "pair": ("GS", "MS"),
            "hedge_ratio": 0.5,
            "z_score": -2.0,
            "half_life": 5.0,
            "side": "long",
            "confidence": 0.9,
        },
        {
            "pair": ("XOM", "CVX"),
            "hedge_ratio": 3.0,
            "z_score": 2.0,
            "half_life": 5.0,
            "side": "short",
            "confidence": 0.8,
        },
    ]
    legs = _build_pair_positions(sigs, capital_usd=100_000.0, gross_cap=1.20)
    by_pair = {}
    for l in legs:
        by_pair.setdefault(l["pair_id"], []).append(l)
    legs_equal_within_pair = all(
        abs(a["size_usd"] - b["size_usd"]) < 1e-6 for a, b in by_pair.values()
    )
    sizes = [l["size_usd"] for l in legs]
    insensitive_to_beta = max(sizes) - min(sizes) < 1e-6  # beta 0.5 vs 3.0 → same size
    beta_carried = all("hedge_ratio" in l for l in legs)
    check(
        "pairs_sizing_dollar_neutral_ignores_beta",
        len(legs) == 4 and legs_equal_within_pair and insensitive_to_beta and beta_carried,
        f"sizes={sizes} beta_carried={beta_carried}",
    )


# ── Sizing never exceeds the single-position cap (2026-07-02 abort regression) ───
def test_sizing_never_exceeds_single_position_cap():
    # With a NON-ROUND equity, a position sized AT the 10% cap must NEVER come out
    # above it: round-half-up used to push it a fraction of a cent over, the strict
    # `>` risk check flagged it, and the trading day was silently aborted. Every
    # size_usd path (parse / fallback / pair legs) must floor to cents.
    import json

    from agents.portfolio_agent import (
        SINGLE_POSITION_CAP,
        _build_pair_positions,
        _equal_weight_fallback,
        _parse_positions,
    )
    from risk.sizing import floor_to_cents, notional

    cap_eq = 100_597.55  # the live equity from the run-2026-07-02 log
    limit = cap_eq * SINGLE_POSITION_CAP  # exact 10% cap in dollars

    # (1) LLM returns a size AT the cap → parsed size must be ≤ the cap.
    raw = json.dumps(
        {
            "positions": [
                {"ticker": "AAA", "weight": SINGLE_POSITION_CAP, "side": "long", "size_usd": limit},
            ]
        }
    )
    parsed = _parse_positions(raw, cap_eq, gross_cap=1.20)
    # (2) equal-weight fallback at the cap.
    fb = _equal_weight_fallback(
        [{"ticker": "BBB", "confidence": 0.9, "drift_direction": "long"}], cap_eq, gross_cap=1.20
    )
    # (3) pair legs at the cap.
    legs = _build_pair_positions(
        [
            {
                "pair": ("GS", "MS"),
                "hedge_ratio": 1.0,
                "z_score": -2.0,
                "half_life": 5.0,
                "side": "long",
                "confidence": 0.8,
            }
        ],
        cap_eq,
        gross_cap=1.20,
    )

    all_pos = parsed + fb + legs
    ok = bool(all_pos) and all(p["size_usd"] <= limit for p in all_pos)  # STRICT ≤, no epsilon
    check(
        "sizing_never_exceeds_single_position_cap",
        ok and floor_to_cents(limit) <= limit and notional(SINGLE_POSITION_CAP, cap_eq) <= limit,
        f"limit={limit} sizes={[p['size_usd'] for p in all_pos]}",
    )


if __name__ == "__main__":
    test_pairs_signal()
    test_pairs_z_stop_skips_blown_out_entry()
    test_two_leg_expansion()
    test_pair_counts_as_one()
    test_pead_revenue_and_quality()
    test_pead_microcap_filtered()
    test_pead_conflict_filtered()
    test_pead_graceful_missing_data()
    test_pead_zero_actual_placeholder_skipped()
    test_pead_null_actual_skipped()
    test_pead_implausible_surprise_skipped()
    test_pead_future_report_date_skipped()
    test_pead_valid_surprise_emits()
    test_pead_sentiment_unavailable_is_none()
    test_pead_real_sentiment_llm_backend()
    test_pead_sentiment_inert_when_flag_off()
    test_pairs_sizing_dollar_neutral_ignores_beta()
    test_sizing_never_exceeds_single_position_cap()

    passed = sum(1 for _, ok in results if ok)
    print("\n" + "=" * 48)
    print(f"RESULT: {passed}/{len(results)} strategy-layer checks passed")
    sys.exit(0 if passed == len(results) else 1)
