"""scripts/audit_eodhd_earnings_depth.py -- EODHD earnings-history DEPTH audit
for a PEAD replication-window feasibility decision. REPORT, do not judge.

For ~60 diverse universe names, pull calendar/earnings 2014-01-01..2022-12-31
via the committed EODHDClient.get_earnings_history code path and report, PER
report-date YEAR:
  * n_events;
  * pct with BOTH actual and estimate EPS non-null (the PEAD surprise needs
    both);
  * pct with a report_date (the point-in-time entry anchor);
  * pct with before/after-market timing (decides same-close vs next-close entry).

This measures whether the earnings feed is DEEP and POPULATED enough before
2022 to register a longer PEAD replication window -- it does NOT decide the
window (that is the director's call after review). No fabrication: fetch errors
are reported per name and excluded from the populated-ness rates.

Run (repo root, EODHD_API_KEY in .env):

    python scripts/audit_eodhd_earnings_depth.py \
        --start 2014-01-01 --end 2022-12-31 \
        --json results/eodhd_earnings_depth_audit.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from connectors.eodhd_connector import EODHDClient  # noqa: E402
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402

N_NAMES = 60


def pick_names(universe: list[str], n: int) -> list[str]:
    """Deterministic diverse pick: alphabetical stride across the universe."""
    uni = sorted(set(universe))
    stride = max(1, len(uni) // n)
    return uni[::stride][:n]


def _year_of(row: dict) -> str | None:
    """Bucket an event by report_date year (the PEAD entry anchor); fall back to
    the fiscal-period `period_date` year when report_date is absent."""
    for key in ("report_date", "period_date"):
        v = row.get(key)
        if v and len(str(v)) >= 4 and str(v)[:4].isdigit():
            return str(v)[:4]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="2014-01-01")
    ap.add_argument("--end", default="2022-12-31")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--n-names", type=int, default=N_NAMES)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set -- cannot audit (reported, not guessed).")
        return 2

    names = pick_names(load_universe(args.universe_file), args.n_names)

    # per-year accumulators across all names
    per_year: dict[str, dict] = defaultdict(
        lambda: {"n_events": 0, "n_actual_and_estimate": 0, "n_report_date": 0, "n_timing": 0}
    )
    fetch_errors: dict[str, str] = {}
    names_ok: list[str] = []

    for i, tk in enumerate(names):
        try:
            rows = client.get_earnings_history(tk, args.start, args.end)
        except Exception as e:  # report, never guess
            fetch_errors[tk] = f"{type(e).__name__}: {e}"
            print(f"[{i + 1:>2}/{len(names)}] {tk:>6}: ERROR {fetch_errors[tk]}")
            continue
        names_ok.append(tk)
        for r in rows:
            year = _year_of(r)
            if year is None:
                year = "unknown"
            y = per_year[year]
            y["n_events"] += 1
            if r.get("actual_eps") is not None and r.get("consensus_eps") is not None:
                y["n_actual_and_estimate"] += 1
            if r.get("report_date"):
                y["n_report_date"] += 1
            if r.get("timing"):
                y["n_timing"] += 1
        print(f"[{i + 1:>2}/{len(names)}] {tk:>6}: {len(rows)} events")

    def pct(num: int, den: int) -> float | None:
        return round(100.0 * num / den, 1) if den else None

    years = sorted(k for k in per_year if k != "unknown")
    year_report: dict[str, dict] = {}
    print("\n" + "=" * 76)
    print(f"EODHD EARNINGS DEPTH -- {len(names_ok)}/{len(names)} names, {args.start}..{args.end}")
    print("=" * 76)
    print(f"{'year':>6} {'n_events':>9} {'pct_act+est':>12} {'pct_repdate':>12} {'pct_timing':>11}")
    print("-" * 76)
    for y in years + (["unknown"] if "unknown" in per_year else []):
        a = per_year[y]
        n = a["n_events"]
        rec = {
            "n_events": n,
            "pct_actual_and_estimate": pct(a["n_actual_and_estimate"], n),
            "pct_with_report_date": pct(a["n_report_date"], n),
            "pct_with_timing": pct(a["n_timing"], n),
        }
        year_report[y] = rec
        print(
            f"{y:>6} {n:>9} {str(rec['pct_actual_and_estimate']):>12} "
            f"{str(rec['pct_with_report_date']):>12} {str(rec['pct_with_timing']):>11}"
        )
    print("-" * 76)
    if fetch_errors:
        print(f"fetch errors ({len(fetch_errors)}): {sorted(fetch_errors)}")

    record = {
        "audited_at": datetime.now(tz=timezone.utc).isoformat(),
        "window": [args.start, args.end],
        "n_names_requested": len(names),
        "n_names_ok": len(names_ok),
        "names": names,
        "fetch_errors": fetch_errors,
        "per_year": year_report,
        "notes": [
            "Report only -- does NOT judge or register a window.",
            "Bucketed by report_date year (fallback period_date); 'unknown' = neither present.",
            "pct_* are over that year's events across the sampled names.",
            "No fabrication: names with a fetch error are excluded, reported in fetch_errors.",
        ],
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=1)
        print(f"written -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
