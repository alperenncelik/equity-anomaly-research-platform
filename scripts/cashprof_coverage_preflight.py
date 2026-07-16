"""scripts/cashprof_coverage_preflight.py -- CbOP EODHD coverage preflight (EXPLORATORY).

THE BINDING DATA RISK, run FIRST: over the 2015+ survivorship-free PIT universe, report
the fraction of name-quarters that have each CbOP input available in EODHD and the
fraction with ENOUGH to compute CbOP at all. If the balance-sheet working-capital flow
items are thin, CbOP is not implementable on EODHD -- this preflight alone may be the
deliverable.

NETWORK: fetches EODHD fundamentals (needs EODHD_API_KEY; caches to disk so re-runs are
warm). Not a registered trial -- writes an EXPLORATORY JSON, never touches
results/test_ledger.json. No fabrication: an absent line item is counted missing; if the
endpoint returns nothing (no key/entitlement) the report says so plainly.

Reproduce:
    python scripts/cashprof_coverage_preflight.py \\
        --json results/cashprof_coverage_preflight.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cashprof.coverage import CBOP_INPUT_FIELDS, coverage_report  # noqa: E402
from cashprof.params import (
    UNIVERSE_SNAPSHOT_DIR,
    UNIVERSE_TIERS,
    WINDOW_END,
    WINDOW_START,
)
from connectors.eodhd_connector import EODHDClient
from pituniverse.membership import load_tiers

DEFAULT_CACHE = "data/cashprof_preflight_fundamentals.json"
DEFAULT_JSON = "results/cashprof_coverage_preflight.json"
REPRODUCE = "python scripts/cashprof_coverage_preflight.py --json " + DEFAULT_JSON

# The additive working-capital-accrual stocks whose coverage is the binding question
# (revenue/COGS/assets are the pre-existing high-coverage fields).
_ACCRUAL_FIELDS = (
    "net_receivables",
    "inventory",
    "prepaid_expenses",
    "accounts_payable",
    "deferred_revenue_current",
    "deferred_revenue_long_term",
    "accrued_expenses",
)
_CORE_ACCRUAL_FIELDS = ("net_receivables", "inventory", "accounts_payable")


def _load_cache(path: str) -> dict:
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def _fetch_fundamentals(client: EODHDClient, tickers: list[str], cache_path: str) -> dict:
    """{ticker: [get_fundamentals_history rows]} with a warm on-disk cache. A name whose
    fetch fails or has no quarterly data caches [] (reported, never fabricated).

    CACHE-POISONING GUARD: a KEYLESS run (no EODHD_API_KEY) gets [] for every symbol from
    get_fundamentals_history -- persisting that would overwrite a valid cache with empties
    and permanently mask real data behind the warm-cache short-circuit. So when the API
    key is absent we DO NOT write the cache at all: any existing valid cache survives
    untouched, and no empty rows are persisted. A genuine EMPTY response under a real key
    is still a valid observation and IS cached."""
    cached = _load_cache(cache_path)
    missing = [tk for tk in tickers if tk not in cached]
    for i, tk in enumerate(missing):
        try:
            cached[tk] = client.get_fundamentals_history(tk)
        except Exception as e:  # noqa: BLE001 -- degrade a single name, keep going
            print(f"  fundamentals fetch failed for {tk}: {e}", file=sys.stderr)
            cached[tk] = []
        if (i + 1) % 100 == 0:
            print(f"  fundamentals: fetched {i + 1}/{len(missing)} missing", file=sys.stderr)
    if missing and not client.api_key:
        print(
            "  WARNING: EODHD_API_KEY unset -- NOT persisting cache (would poison it with "
            "empty rows); existing cache left untouched.",
            file=sys.stderr,
        )
    elif missing:
        os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
        with open(cache_path, "w") as f:
            json.dump(cached, f)
    return cached


def _window_filter(rows_by_ticker: dict, start: str, end: str) -> dict:
    """Keep only rows whose period_end_date falls in [start, end] (the 2015+ sample)."""
    out: dict = {}
    for tk, rows in rows_by_ticker.items():
        kept = [r for r in rows if r.get("period_end_date") and start <= r["period_end_date"] <= end]
        if kept:
            out[tk] = kept
    return out


def _enumerate_raw_keys(client: EODHDClient, tickers: list[str]) -> dict:
    """Union + per-key frequency of the ACTUAL Income_Statement / Balance_Sheet quarterly
    keys EODHD returns over a sample -- the ground-truth enumeration that confirms the
    candidate-key mapping. Empty when the raw endpoint returns nothing."""
    inc_freq: dict[str, int] = {}
    bal_freq: dict[str, int] = {}
    n = 0
    for tk in tickers:
        payload = client.get_fundamentals_raw(tk)
        fin = (payload or {}).get("Financials") or {}
        inc_q = (fin.get("Income_Statement") or {}).get("quarterly") or {}
        bal_q = (fin.get("Balance_Sheet") or {}).get("quarterly") or {}
        if not inc_q and not bal_q:
            continue
        n += 1
        for q in inc_q.values():
            for k in q or {}:
                inc_freq[k] = inc_freq.get(k, 0) + 1
        for q in bal_q.values():
            for k in q or {}:
                bal_freq[k] = bal_freq.get(k, 0) + 1
    return {
        "sampled_names_with_data": n,
        "income_statement_keys": dict(sorted(inc_freq.items())),
        "balance_sheet_keys": dict(sorted(bal_freq.items())),
    }


def _verdict(report: dict, raw_ok: bool) -> str:
    cov = report["field_coverage"]
    computable = report["computable"]["fraction_computable"]
    core = min(cov[f]["fraction"] for f in _CORE_ACCRUAL_FIELDS)
    accrual_mean = sum(cov[f]["fraction"] for f in _ACCRUAL_FIELDS) / len(_ACCRUAL_FIELDS)
    if report["computable"]["name_quarters"] == 0:
        return (
            "NO DATA: the EODHD fundamentals endpoint returned no quarterly rows over the "
            "universe (missing EODHD_API_KEY or no fundamentals entitlement). Coverage "
            "UNDETERMINED -- rerun with a valid key/entitlement."
        )
    if computable >= 0.5 and core >= 0.5:
        note = "" if raw_ok else " (raw-key enumeration returned nothing -- rerun to confirm mapping)"
        return (
            f"CbOP appears IMPLEMENTABLE on EODHD: {computable:.0%} of name-quarters are "
            f"CbOP-computable and the core accrual stocks (receivables/inventory/payables) "
            f"cover >= {core:.0%}. Proceed to the powered signal run.{note}"
        )
    if core < 0.2 or accrual_mean < 0.2:
        return (
            f"CbOP NOT meaningfully implementable on EODHD: the working-capital accrual "
            f"flow items are thin (core accrual coverage {core:.0%}, mean {accrual_mean:.0%}). "
            f"With most component changes zero-filled, CbOP collapses toward raw OP -- the "
            f"accrual adjustment adds little. EODHD cannot support a distinct CbOP; a powered "
            f"test needs a richer fundamentals source (Sharadar)."
        )
    return (
        f"UNCERTAIN-DUE-TO-COVERAGE: {computable:.0%} CbOP-computable, core accrual coverage "
        f"{core:.0%}, mean accrual coverage {accrual_mean:.0%}. Partial accrual data -- CbOP "
        f"is only partly distinct from OP on EODHD. Judge against the OP/GP controls in the run."
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="CbOP EODHD coverage preflight (exploratory)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--tiers", default=",".join(str(t) for t in UNIVERSE_TIERS))
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--limit", type=int, default=0, help="sample only the first N names (0 = all)")
    ap.add_argument("--raw-key-sample", type=int, default=25, help="names to enumerate raw keys from")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    tiers = tuple(int(t) for t in args.tiers.split(",") if t.strip())
    membership = load_tiers(args.snapshot_dir, tiers)  # survivorship-free (delisted included)
    names = sorted(membership.all_names())
    if args.limit and args.limit > 0:
        names = names[: args.limit]
    print(f"[cashprof-preflight] universe tiers {tiers}: {len(names)} names", file=sys.stderr)

    client = EODHDClient()
    rows_by_ticker = _fetch_fundamentals(client, names, args.cache)
    windowed = _window_filter(rows_by_ticker, args.start, args.end)
    report = coverage_report(windowed)
    raw = _enumerate_raw_keys(client, names[: max(0, args.raw_key_sample)])
    verdict = _verdict(report, raw_ok=raw["sampled_names_with_data"] > 0)

    out = {
        "exploratory": True,
        "registered": False,
        "window": {"start": args.start, "end": args.end},
        "universe": {"snapshot_dir": args.snapshot_dir, "tiers": list(tiers), "n_names": len(names)},
        "candidate_field_mapping_note": (
            "EODHD candidate-key mapping is confirmed by raw_keys_seen below; absent line "
            "items are counted missing (never fabricated). CbOP inputs: "
            + ", ".join(CBOP_INPUT_FIELDS)
        ),
        "coverage": report,
        "raw_keys_seen": raw,
        "verdict": verdict,
        "reproduce": REPRODUCE,
    }
    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(out, f, indent=1, default=float)

    print("\n" + "=" * 72)
    print("CbOP COVERAGE PREFLIGHT (exploratory, off-ledger)")
    print(f"  name-quarters (2015+): {report['computable']['name_quarters']}")
    print(f"  CbOP-computable fraction: {report['computable']['fraction_computable']:.1%}")
    for f in _ACCRUAL_FIELDS:
        print(f"    {f:<28} coverage {report['field_coverage'][f]['fraction']:.1%}")
    print(f"\nVERDICT: {verdict}")
    print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
