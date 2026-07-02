"""scripts/audit_pead_feasibility.py — OFFLINE, dev-only PEAD BACKTEST-FEASIBILITY
DATA AUDIT (NOT a backtest engine).

The question: do we have clean, POINT-IN-TIME earnings-surprise history to backtest
Post-Earnings Announcement Drift, or would a backtest just measure data noise?

It pulls historical earnings events for a sector-diverse sample of ~30 liquid
tickers over a window (default 2022-01-01 → 2026-06-30) via the SAME connector the
live PEAD strategy uses (EODHDClient — no new paid source), classifies every event
with backtest/pead_audit.py (coverage / plausibility / timing / history depth), and
prints + writes a JSON report ending in a PRE-REGISTERED go/no-go verdict.

Like scripts/audit_pead_earnings.py this is never run by the scheduler and hits the
network ONLY here (the classification logic is unit-tested offline). Each ticker's
raw rows are memoized to an on-disk JSON cache so reruns are network-free.

Run from the repo root (needs EODHD_API_KEY in the env / .env):

    python scripts/audit_pead_feasibility.py
    python scripts/audit_pead_feasibility.py --start 2022-01-01 --end 2026-06-30 \
        --json pead_feasibility.json --tickers AAPL,MSFT,JPM
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.pead_audit import (  # noqa: E402
    EARLY_START_BY,
    POINT_IN_TIME_CAVEATS,
    aggregate_all,
    classify_event,
    evaluate_verdict,
)
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402

# ~30 liquid names spread across GICS sectors (dev-only sample; symbols, not data).
DEFAULT_TICKERS = [
    "AAPL",
    "MSFT",
    "NVDA",
    "GOOGL",
    "AMZN",
    "META",  # Info Tech / Comm
    "NFLX",
    "DIS",  # Communication Services
    "JPM",
    "BAC",
    "GS",
    "V",
    "MA",  # Financials
    "JNJ",
    "UNH",
    "PFE",
    "ABBV",  # Health Care
    "XOM",
    "CVX",  # Energy
    "WMT",
    "COST",
    "HD",
    "MCD",  # Consumer Disc./Staples retail
    "PG",
    "KO",  # Consumer Staples
    "CAT",
    "BA",
    "HON",  # Industrials
    "NEE",  # Utilities
    "LIN",  # Materials
    "AMT",  # Real Estate
]

DEFAULT_CACHE_DIR = "data/pead_audit_cache"


def _cache_path(cache_dir: str, ticker: str, start: str, end: str) -> str:
    safe = str(ticker).replace("/", "_").replace(os.sep, "_")
    return os.path.join(cache_dir, f"{safe}_{start}_{end}.json")


def fetch_events(
    client: EODHDClient, ticker: str, start: str, end: str, cache_dir: str, use_cache: bool
) -> tuple[list[dict], bool]:
    """Return (raw_rows, was_cache_hit). Memoizes each ticker's raw rows to disk so
    reruns are network-free. A None/empty pull is persisted as [] (a real answer),
    distinguishable from 'not cached' (no file)."""
    path = _cache_path(cache_dir, ticker, start, end)
    if use_cache and os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f), True
        except (OSError, ValueError):
            pass  # unreadable → refetch
    rows = client.get_earnings_history(ticker, start, end)
    if use_cache:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(rows, f)
        os.replace(tmp, path)
    return rows, False


# ── reporting ─────────────────────────────────────────────────────────────────


def _pct(x) -> str:
    return f"{x * 100:.1f}%" if isinstance(x, (int, float)) else "n/a"


def _sig(x) -> str:
    return f"{x:+.4f}" if isinstance(x, (int, float)) else "n/a"


def print_report(agg: dict, verdict: dict, max_abs: float) -> None:
    print("\n" + "=" * 78)
    print("PEAD BACKTEST-FEASIBILITY DATA AUDIT — EODHD earnings surprise (EPS)")
    print("=" * 78)
    print(
        f"Tickers: {agg['n_tickers']} | Events: {agg['n_events']} | "
        f"Avg events/ticker: {agg['avg_events_per_ticker']} | "
        f"PEAD_MAX_ABS_SURPRISE={max_abs}"
    )
    print("-" * 78)
    print("COVERAGE (surprise needs BOTH a non-null estimate AND actual):")
    print(f"  computable coverage : {_pct(agg['coverage'])}")
    print(f"  usable (plausible)  : {_pct(agg['usable_rate'])}")
    print(f"  revenue coverage    : {_pct(agg['revenue_coverage'])}  → {verdict['revenue_note']}")
    print("PLAUSIBILITY (known bad patterns):")
    print(f"  actual==0 placeholder rate : {_pct(agg['placeholder_rate'])}")
    print(f"  |surprise|>max_abs rate    : {_pct(agg['exceeds_rate'])}")
    d = agg["surprise_distribution"]
    if d.get("n"):
        print(
            "  usable surprise dist       : "
            f"min {_sig(d['min'])}  p05 {_sig(d['p05'])}  median {_sig(d['median'])}  "
            f"mean {_sig(d['mean'])}  p95 {_sig(d['p95'])}  max {_sig(d['max'])}  "
            f"std {_sig(d['std'])}"
        )
    print("TIMING & HISTORY:")
    print(f"  report_date present : {_pct(agg['report_date_rate'])}")
    print(f"  before/after known  : {_pct(agg['timing_known_rate'])}")
    print(
        f"  early history (by {EARLY_START_BY}) : "
        f"{agg['n_tickers_early_start']}/{agg['n_tickers']} tickers "
        f"({_pct(agg['early_start_rate'])})"
    )

    print("-" * 78)
    print(
        f"{'ticker':8}{'events':>7}{'cover':>8}{'usable':>8}{'place':>7}{'timing':>8}"
        f"{'earliest':>13}{'dups':>6}"
    )
    for t, s in agg["per_ticker"].items():
        print(
            f"{t:8}{s['n_events']:>7}{_pct(s['coverage']):>8}{_pct(s['usable_rate']):>8}"
            f"{_pct(s['placeholder_rate']):>7}{_pct(s['timing_known_rate']):>8}"
            f"{str(s['earliest_usable'] or '—'):>13}{len(s['duplicate_report_dates']):>6}"
        )

    print("-" * 78)
    print("POINT-IN-TIME RISK — what a single snapshot CANNOT verify:")
    for c in POINT_IN_TIME_CAVEATS:
        print(f"  · {c}")

    print("-" * 78)
    print("PRE-REGISTERED VERDICT (thresholds fixed before the run):")
    for c in verdict["checks"]:
        mark = "PASS" if c["passed"] else "FAIL"
        tag = "core" if c["core"] else "sec "
        act = _pct(c["actual"]) if c["actual"] is not None else "n/a"
        print(
            f"  [{mark}] ({tag}) {c['name']:26} {act:>8}  "
            f"(need {c['direction']} {_pct(c['threshold'])})"
        )
    print("=" * 78)
    print(f"  VERDICT: {verdict['verdict']}  ({verdict['revenue_note']} surprise)")
    rp = verdict["recommended_period"]
    print(
        f"  Recommended universe: {verdict['recommended_universe_size']} tickers "
        f"clearing the core data bars"
    )
    print(f"  Common backtestable start: {rp['start'] or 'n/a'} ({rp['note']})")
    if verdict["recommended_universe"]:
        print("  → " + ", ".join(verdict["recommended_universe"]))
    print("=" * 78)


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD backtest-feasibility data audit.")
    ap.add_argument("--start", default="2022-01-01", help="history start YYYY-MM-DD")
    ap.add_argument("--end", default="2026-06-30", help="history end YYYY-MM-DD")
    ap.add_argument("--tickers", default=None, help="comma-separated override of the sample")
    ap.add_argument("--json", default=None, help="optional JSON report path")
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR, help="on-disk raw-rows cache dir")
    ap.add_argument("--no-cache", action="store_true", help="bypass the on-disk cache")
    args = ap.parse_args()

    tickers = (
        [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
        if args.tickers
        else list(DEFAULT_TICKERS)
    )
    max_abs = get_settings().pead_max_abs_surprise

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set — cannot fetch earnings history. Nothing fabricated.")
        return

    print(
        f"Auditing {len(tickers)} tickers, {args.start}→{args.end} via EODHD "
        f"(cached in {args.cache_dir}). First run hits the network once per ticker…"
    )
    per_ticker: dict[str, list] = {}
    hits = misses = empty = 0
    for t in tickers:
        rows, hit = fetch_events(
            client, t, args.start, args.end, args.cache_dir, use_cache=not args.no_cache
        )
        hits += hit
        misses += not hit
        if not rows:
            empty += 1
        per_ticker[t] = [classify_event(r, max_abs) for r in rows]

    agg = aggregate_all(per_ticker)
    verdict = evaluate_verdict(agg)
    print(f"Fetched: {misses} network, {hits} cached | {empty} ticker(s) returned no rows")
    print_report(agg, verdict, max_abs)

    if args.json:
        report = {
            "window": {"start": args.start, "end": args.end},
            "max_abs_surprise": max_abs,
            "aggregate": {k: v for k, v in agg.items() if k != "per_ticker"},
            "per_ticker": agg["per_ticker"],
            "events": {t: [e.to_dict() for e in evs] for t, evs in per_ticker.items()},
            "verdict": verdict,
        }
        with open(args.json, "w") as f:
            json.dump(report, f, indent=2)
        print(f"Wrote JSON {args.json}")


if __name__ == "__main__":
    main()
