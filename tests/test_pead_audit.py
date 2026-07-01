"""test_pead_audit.py — OFFLINE tests for the PEAD data-feasibility audit logic,
network-free on a SYNTHETIC earnings sample.

Covers the classification that decides whether a PEAD backtest is trustworthy:
  (a) coverage — a surprise is computable ONLY with a non-null estimate AND actual;
  (b) plausibility — the known bad patterns are flagged (actual==0 placeholder →
      phantom ±100%, |surprise|>max_abs artifact, exact-zero, consensus==0);
  (c) the `usable` flag mirrors strategies/pead_strategy._eps_surprise EXACTLY;
  (d) timing / report-date presence + duplicate-date detection;
  (e) aggregate rates + surprise distribution are correct;
  (f) the PRE-REGISTERED verdict maps clean vs noisy data → GO / CONDITIONAL / NO_GO.

The network fetch lives ONLY in scripts/audit_pead_feasibility.py (never here).
"""

from __future__ import annotations

from backtest.pead_audit import (
    FLAG_ACTUAL_ZERO_PLACEHOLDER,
    FLAG_BAD_REPORT_DATE,
    FLAG_CONSENSUS_ZERO,
    FLAG_EXACT_ZERO_SURPRISE,
    FLAG_EXCEEDS_MAX_ABS,
    FLAG_NO_ACTUAL,
    FLAG_NO_ESTIMATE,
    FLAG_TIMING_UNKNOWN,
    aggregate_all,
    aggregate_ticker,
    classify_event,
    evaluate_verdict,
)
from strategies.pead_strategy import _eps_surprise

MAX_ABS = 1.0


def _row(**kw) -> dict:
    base = {
        "ticker": "AAA",
        "report_date": "2023-05-01",
        "period_date": "2023-03-31",
        "timing": "AfterMarket",
        "actual_eps": 1.10,
        "consensus_eps": 1.00,
        "revenue_actual": None,
        "revenue_estimate": None,
    }
    base.update(kw)
    return base


# ── (a) coverage: computable requires BOTH estimate and actual ────────────────


def test_coverage_requires_estimate_and_actual():
    good = classify_event(_row(actual_eps=1.1, consensus_eps=1.0), MAX_ABS)
    assert good.computable and good.usable
    assert abs(good.eps_surprise - 0.10) < 1e-9
    assert good.flags == []  # clean event raises no flags

    no_act = classify_event(_row(actual_eps=None), MAX_ABS)
    assert not no_act.computable and not no_act.usable
    assert FLAG_NO_ACTUAL in no_act.flags and no_act.eps_surprise is None

    no_est = classify_event(_row(consensus_eps=None), MAX_ABS)
    assert not no_est.computable and FLAG_NO_ESTIMATE in no_est.flags


# ── (b) plausibility: the known bad patterns are flagged ──────────────────────


def test_actual_zero_is_placeholder_not_minus_100pct():
    e = classify_event(_row(actual_eps=0.0, consensus_eps=1.0), MAX_ABS)
    # computable in the arithmetic sense, but NOT usable — a phantom -100% surprise.
    assert e.computable and not e.usable
    assert FLAG_ACTUAL_ZERO_PLACEHOLDER in e.flags
    assert e.eps_surprise is None
    assert abs(e.raw_eps_surprise - (-1.0)) < 1e-9  # raw kept for the distribution


def test_exceeds_max_abs_is_flagged():
    e = classify_event(_row(actual_eps=5.0, consensus_eps=1.0), MAX_ABS)  # +400%
    assert e.computable and not e.usable
    assert FLAG_EXCEEDS_MAX_ABS in e.flags and e.eps_surprise is None


def test_consensus_zero_cannot_normalize():
    e = classify_event(_row(actual_eps=1.0, consensus_eps=0.0), MAX_ABS)
    assert not e.computable and FLAG_CONSENSUS_ZERO in e.flags
    assert e.eps_surprise is None and e.raw_eps_surprise is None


def test_exact_zero_surprise_is_usable_but_flagged():
    e = classify_event(_row(actual_eps=1.0, consensus_eps=1.0), MAX_ABS)
    assert e.computable and e.usable  # actual==consensus (both nonzero): tradable, no signal
    assert e.eps_surprise == 0.0 and FLAG_EXACT_ZERO_SURPRISE in e.flags


# ── (c) `usable` mirrors the live strategy's _eps_surprise EXACTLY ────────────


def test_usable_matches_strategy_eps_surprise():
    cases = [
        (1.10, 1.00),
        (0.0, 1.00),  # placeholder → None
        (1.00, 0.0),  # consensus zero → None
        (5.00, 1.00),  # exceeds max_abs → None
        (1.00, 1.00),  # exact zero → 0.0
        (0.90, 1.00),  # miss
        (None, 1.00),
        (1.00, None),
    ]
    for actual, consensus in cases:
        e = classify_event(_row(actual_eps=actual, consensus_eps=consensus), MAX_ABS)
        expected = _eps_surprise(actual, consensus, MAX_ABS)
        assert e.eps_surprise == expected, (actual, consensus, e.eps_surprise, expected)
        assert e.usable == (expected is not None)


# ── (d) timing / report-date presence ─────────────────────────────────────────


def test_timing_and_report_date_flags():
    unknown = classify_event(_row(timing=None), MAX_ABS)
    assert not unknown.timing_known and FLAG_TIMING_UNKNOWN in unknown.flags

    known = classify_event(_row(timing="BeforeMarket"), MAX_ABS)
    assert known.timing_known and FLAG_TIMING_UNKNOWN not in known.flags

    bad_date = classify_event(_row(report_date="not-a-date"), MAX_ABS)
    assert not bad_date.report_date_ok and FLAG_BAD_REPORT_DATE in bad_date.flags


# ── (e) aggregation: rates, duplicates, distribution ──────────────────────────


def test_aggregate_ticker_rates_and_duplicates():
    events = [
        classify_event(_row(report_date="2022-05-01", actual_eps=1.1, consensus_eps=1.0), MAX_ABS),
        classify_event(_row(report_date="2022-08-01", actual_eps=0.0, consensus_eps=1.0), MAX_ABS),
        classify_event(_row(report_date="2022-08-01", actual_eps=1.2, consensus_eps=1.0), MAX_ABS),
        classify_event(_row(report_date="2022-11-01", actual_eps=None, consensus_eps=1.0), MAX_ABS),
    ]
    s = aggregate_ticker("AAA", events)
    assert s["n_events"] == 4
    assert s["n_computable"] == 3  # the None-actual one is not computable
    assert s["n_usable"] == 2  # placeholder excluded
    assert s["n_placeholder"] == 1
    assert s["coverage"] == 0.75 and s["usable_rate"] == 0.5
    assert s["earliest_usable"] == "2022-05-01"
    assert s["duplicate_report_dates"] == ["2022-08-01"]
    assert s["early_start_ok"] is True  # first usable event <= 2022-06-30


def test_aggregate_all_distribution():
    per = {
        "AAA": [
            classify_event(_row(actual_eps=1.1, consensus_eps=1.0), MAX_ABS),  # +0.10
            classify_event(_row(actual_eps=0.9, consensus_eps=1.0), MAX_ABS),  # -0.10
        ]
    }
    agg = aggregate_all(per)
    assert agg["n_tickers"] == 1 and agg["n_events"] == 2
    assert agg["coverage"] == 1.0 and agg["usable_rate"] == 1.0
    d = agg["surprise_distribution"]
    assert d["n"] == 2 and abs(d["min"] + 0.10) < 1e-9 and abs(d["max"] - 0.10) < 1e-9
    assert abs(d["mean"]) < 1e-9


# ── (f) PRE-REGISTERED verdict: clean → GO, noisy → NO_GO ─────────────────────


def _clean_events(n: int, ticker: str) -> list:
    """n clean, plausible, timed events with early history for one ticker."""
    out = []
    for i in range(n):
        # deterministic small beats/misses, all within max_abs, none actual==0
        actual = 1.0 + (0.05 if i % 2 == 0 else -0.05)
        rd = f"2022-0{(i % 3) + 1}-15"  # spans early-2022 → early history OK
        out.append(
            classify_event(
                _row(ticker=ticker, report_date=rd, actual_eps=actual, consensus_eps=1.0),
                MAX_ABS,
            )
        )
    return out


def test_verdict_go_on_clean_data():
    per = {f"T{i}": _clean_events(8, f"T{i}") for i in range(5)}
    agg = aggregate_all(per)
    v = evaluate_verdict(agg)
    assert v["verdict"] == "GO"
    assert all(c["passed"] for c in v["checks"])
    assert v["revenue_note"] == "EPS-only"  # no revenue in the sample
    assert v["recommended_universe_size"] == 5


def test_verdict_no_go_on_placeholder_heavy_data():
    # Half the events are actual==0 placeholders → usable/placeholder bars fail.
    per = {}
    for t in range(4):
        evs = []
        for i in range(8):
            actual = 0.0 if i % 2 == 0 else 1.1
            evs.append(
                classify_event(_row(ticker=f"P{t}", actual_eps=actual, consensus_eps=1.0), MAX_ABS)
            )
        per[f"P{t}"] = evs
    agg = aggregate_all(per)
    v = evaluate_verdict(agg)
    assert v["verdict"] == "NO_GO"
    failed = {c["name"] for c in v["checks"] if not c["passed"]}
    assert "Placeholder rate" in failed


def test_verdict_conditional_when_only_timing_missing():
    # Clean & plausible surprises, but timing is never provided → CORE pass,
    # SECONDARY (timing) fail → CONDITIONAL.
    per = {}
    for t in range(4):
        evs = [
            classify_event(
                _row(
                    ticker=f"C{t}",
                    timing=None,
                    report_date=f"2022-0{(i % 3) + 1}-10",
                    actual_eps=1.0 + (0.04 if i % 2 else -0.04),
                    consensus_eps=1.0,
                ),
                MAX_ABS,
            )
            for i in range(8)
        ]
        per[f"C{t}"] = evs
    agg = aggregate_all(per)
    v = evaluate_verdict(agg)
    assert v["verdict"] == "CONDITIONAL"
    core_ok = all(c["passed"] for c in v["checks"] if c["core"])
    timing_check = next(c for c in v["checks"] if c["name"] == "Timing-known rate")
    assert core_ok and not timing_check["passed"]
