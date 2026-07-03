"""scripts/audit_eodhd_earnings_tier23.py -- EODHD earnings-history DEPTH audit for a ~100-name
RANDOM sample of the PIT tier2/3 universe, 2015-01-01..2026-06-30. REPORT, do not judge, do NOT
register.

This is the C2 (small/mid-cap PEAD) registration PREREQUISITE (docs/hypothesis-proposals-
2026-07b.md): the large-cap depth audit (results/eodhd_earnings_depth_audit.json) does not
cover tier2/3, whose earnings coverage is thinner. Per report-date YEAR it reports:
  * n_events;
  * pct with BOTH actual and estimate EPS non-null (the PEAD surprise needs both);
  * pct with a report_date (the point-in-time entry anchor);
  * pct with before/after-market timing.

COVERAGE FLOOR (fixed in the memo, applied AT C2 REGISTRATION -- NOT here): years with < 70%
actual+estimate coverage in this sample are trimmed from C2's window. This script only FLAGS
those years; it registers nothing. No fabrication: fetch errors are reported per name and
excluded from the rates. The sample is a FIXED-SEED random draw (reproducible).

    python scripts/audit_eodhd_earnings_tier23.py --start 2015-01-01 --end 2026-06-30 \
        --json results/eodhd_earnings_tier23_audit.json
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from connectors.eodhd_connector import EODHDClient  # noqa: E402
from pituniverse.membership import load_tiers  # noqa: E402

N_NAMES = 100
SAMPLE_SEED = 20260703  # fixed -> reproducible random draw
COVERAGE_FLOOR_PCT = 70.0  # memo: years below this are trimmed from C2's window AT REGISTRATION


def _year_of(row: dict) -> str | None:
    for key in ("report_date", "period_date"):
        v = row.get(key)
        if v and len(str(v)) >= 4 and str(v)[:4].isdigit():
            return str(v)[:4]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--snapshot-dir", default="data/universes")
    ap.add_argument("--n-names", type=int, default=N_NAMES)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set -- cannot audit (reported, not guessed).")
        return 2

    pool = sorted(load_tiers(args.snapshot_dir, (2, 3)).all_names())
    names = sorted(random.Random(SAMPLE_SEED).sample(pool, min(args.n_names, len(pool))))
    print(
        f"tier2/3 pool: {len(pool)} names; sampled {len(names)} (seed {SAMPLE_SEED})",
        file=sys.stderr,
    )

    per_year: dict[str, dict] = defaultdict(
        lambda: {"n_events": 0, "n_actual_and_estimate": 0, "n_report_date": 0, "n_timing": 0}
    )
    fetch_errors: dict[str, str] = {}
    names_ok: list[str] = []

    for i, tk in enumerate(names):
        try:
            rows = client.get_earnings_history(tk, args.start, args.end)
        except Exception as e:
            fetch_errors[tk] = f"{type(e).__name__}: {e}"
            print(f"[{i + 1:>3}/{len(names)}] {tk:>8}: ERROR {fetch_errors[tk]}", file=sys.stderr)
            continue
        names_ok.append(tk)
        for r in rows:
            year = _year_of(r) or "unknown"
            y = per_year[year]
            y["n_events"] += 1
            if r.get("actual_eps") is not None and r.get("consensus_eps") is not None:
                y["n_actual_and_estimate"] += 1
            if r.get("report_date"):
                y["n_report_date"] += 1
            if r.get("timing"):
                y["n_timing"] += 1
        if (i + 1) % 20 == 0:
            print(f"  ...{i + 1}/{len(names)}", file=sys.stderr)

    def pct(num: int, den: int) -> float | None:
        return round(100.0 * num / den, 1) if den else None

    years = sorted(k for k in per_year if k != "unknown")
    year_report: dict[str, dict] = {}
    years_below_floor: list[str] = []
    print("\n" + "=" * 78)
    print(
        f"EODHD TIER2/3 EARNINGS DEPTH -- {len(names_ok)}/{len(names)} names, {args.start}..{args.end}"
    )
    print("=" * 78)
    print(
        f"{'year':>6} {'n_events':>9} {'pct_act+est':>12} {'pct_repdate':>12} {'pct_timing':>11} {'floor':>6}"
    )
    print("-" * 78)
    for y in years + (["unknown"] if "unknown" in per_year else []):
        a = per_year[y]
        n = a["n_events"]
        p_ae = pct(a["n_actual_and_estimate"], n)
        rec = {
            "n_events": n,
            "pct_actual_and_estimate": p_ae,
            "pct_with_report_date": pct(a["n_report_date"], n),
            "pct_with_timing": pct(a["n_timing"], n),
        }
        year_report[y] = rec
        below = y != "unknown" and isinstance(p_ae, (int, float)) and p_ae < COVERAGE_FLOOR_PCT
        if below:
            years_below_floor.append(y)
        print(
            f"{y:>6} {n:>9} {str(rec['pct_actual_and_estimate']):>12} "
            f"{str(rec['pct_with_report_date']):>12} {str(rec['pct_with_timing']):>11} "
            f"{'TRIM' if below else 'ok':>6}"
        )
    print("-" * 78)
    print(
        f"Years < {COVERAGE_FLOOR_PCT:.0f}% actual+estimate (would be TRIMMED at C2 registration): {years_below_floor or 'none'}"
    )
    if fetch_errors:
        print(f"fetch errors ({len(fetch_errors)}): {sorted(fetch_errors)}")

    record = {
        "audited_at": datetime.now(tz=timezone.utc).isoformat(),
        "purpose": "C2 registration prerequisite -- REPORT ONLY, no registration.",
        "window": [args.start, args.end],
        "sample": {"tier2_3_pool": len(pool), "n_sampled": len(names), "seed": SAMPLE_SEED},
        "n_names_requested": len(names),
        "n_names_ok": len(names_ok),
        "names": names,
        "fetch_errors": fetch_errors,
        "per_year": year_report,
        "coverage_floor": {
            "floor_pct": COVERAGE_FLOOR_PCT,
            "years_below_floor": years_below_floor,
            "rule": "Years < 70% actual+estimate coverage are TRIMMED from C2's window AT "
            "REGISTRATION (docs/research/hypothesis-proposals-2026-07b.md). This audit only flags them.",
        },
        "notes": [
            "Report only -- does NOT judge or register a window.",
            "Bucketed by report_date year (fallback period_date); 'unknown' = neither present.",
            "pct_* are over that year's events across the sampled names.",
            "No fabrication: names with a fetch error are excluded, reported in fetch_errors.",
            "Fixed-seed random sample of PIT tier2/3 membership (reproducible).",
        ],
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=1)
        print(f"written -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
