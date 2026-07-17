"""scripts/eodhd_fundamentals_quality.py -- EXPLORATORY EODHD fundamentals data-quality forensics.

Off-ledger DIAGNOSTIC (not a factor test, no GO/NO-GO). Over the 2015+ survivorship-free PIT
universe, measures whether EODHD fundamentals quality DEGRADES post-2020 -- per-year and
sub-period A (period_end <= 2020-12-31) vs B (>= 2021-01-01): field coverage, real-filing-date
rate, universe/OP-input completeness, recency/staleness, and value-sanity. If quality degrades
materially in B, the observed profitability/OP/GP decay is partly a data-quality artifact; if it
is stable, the decay is more likely real. NOT a registered trial.

NETWORK (needs EODHD_API_KEY; reuses the warm keyless-guarded fundamentals cache). No
fabrication -- absent line items are counted; structurally-absent fields are excluded from the
degradation call.

Reproduce:
    python scripts/eodhd_fundamentals_quality.py --json results/eodhd_fundamentals_quality_2015plus.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cashprof.dataquality import analyze_quality, assess_degradation  # noqa: E402

REPRODUCE = "python scripts/eodhd_fundamentals_quality.py --json results/eodhd_fundamentals_quality_2015plus.json"
DEFAULT_JSON = "results/eodhd_fundamentals_quality_2015plus.json"


def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def _conclude(report: dict, deg: dict) -> str:
    a, b = report["subperiods"]["A"], report["subperiods"]["B"]
    call = (
        "DEGRADES materially post-2020 (supports the data-quality-artifact hypothesis for the "
        "factor decay)"
        if deg["degrades_post_2020"]
        else "STAYS STABLE post-2020 (supports the profitability/OP/GP decay being real alpha "
        "loss, not a data artifact)"
    )
    return (
        f"EODHD fundamentals quality, sub-period A (2015-2020) vs B (2021-2026): real-filing-date "
        f"rate {_pct(a['real_filing_rate'])} -> {_pct(b['real_filing_rate'])}; OP-input coverage "
        f"{_pct(a['op_input_complete_frac'])} -> {_pct(b['op_input_complete_frac'])}; mean factor-"
        f"field coverage {_pct(a['mean_field_coverage'])} -> {_pct(b['mean_field_coverage'])} "
        f"(A rows {a['n_rows']}, B rows {b['n_rows']}). -> {call}. "
        f"{('Drivers: ' + '; '.join(deg['drivers']) + '. ') if deg['drivers'] else ''}"
        f"Structurally-absent/sparse fields excluded from the call. Exploratory diagnostic only."
    )


def build_report(rows_by_ticker: dict, universe_names, *, git_commit=None, reproduce: str = REPRODUCE):
    """DI core (no network): analyze quality + assemble the JSON-safe payload + conclusion."""
    report = analyze_quality(rows_by_ticker, universe_names)
    deg = assess_degradation(report)
    conclusion = _conclude(report, deg)
    payload = {
        "exploratory": True,
        "registered": False,
        "study": "EODHD fundamentals data-quality forensics, 2015+ (2015-20 vs 2021-26)",
        "subperiod_definitions": {
            "A": "rows with period_end_date <= 2020-12-31",
            "B": "rows with period_end_date >= 2021-01-01",
        },
        **report,
        "degradation_assessment": deg,
        "reproduce": reproduce,
        "git_commit": git_commit,
        "conclusion": conclusion,
    }
    return payload, conclusion


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from cashprof.params import UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS
    from connectors.eodhd_connector import EODHDClient
    from pituniverse.membership import load_tiers
    from scripts.run_cashprof import _load_fundamentals  # keyless-guarded warm cache

    ap = argparse.ArgumentParser(description="EODHD fundamentals data-quality forensics (2015+)")
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--json", default=DEFAULT_JSON)
    args = ap.parse_args()

    membership = load_tiers(args.snapshot_dir, UNIVERSE_TIERS)  # survivorship-free
    names = sorted(membership.all_names())
    client = EODHDClient()
    rows_by_ticker = _load_fundamentals(client, names)

    payload, conclusion = build_report(rows_by_ticker, names, git_commit=_git_commit())
    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)  # native types only

    a, b = payload["subperiods"]["A"], payload["subperiods"]["B"]
    print("\n" + "=" * 72)
    print("EODHD FUNDAMENTALS DATA-QUALITY FORENSICS (exploratory, off-ledger)")
    print(f"  A (2015-2020): rows {a['n_rows']}, real-filing {_pct(a['real_filing_rate'])}, OP-input {_pct(a['op_input_complete_frac'])}, mean-cov {_pct(a['mean_field_coverage'])}")
    print(f"  B (2021-2026): rows {b['n_rows']}, real-filing {_pct(b['real_filing_rate'])}, OP-input {_pct(b['op_input_complete_frac'])}, mean-cov {_pct(b['mean_field_coverage'])}")
    print(f"\nCONCLUSION: {conclusion}")
    print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
