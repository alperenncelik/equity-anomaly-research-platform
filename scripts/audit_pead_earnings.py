"""
scripts/audit_pead_earnings.py — opt-in diagnostic for PEAD earnings-data quality.

Dumps the RAW EODHD earnings-calendar rows for the lookback window (code, actual,
estimate, report_date, date) so we can confirm exactly what EODHD returns for
names it has NOT actually reported yet (expecting actual = 0 or null) — the root
cause of phantom -100% surprises.

The network call lives ONLY in this script (never in tests). Run from repo root:

    python scripts/audit_pead_earnings.py [--days N]
"""

from __future__ import annotations

import argparse
import os
from datetime import date, timedelta

import requests
from dotenv import load_dotenv

load_dotenv()


def main() -> None:
    ap = argparse.ArgumentParser(description="Dump raw EODHD earnings rows.")
    ap.add_argument("--days", type=int, default=5, help="lookback window (days)")
    args = ap.parse_args()

    key = os.getenv("EODHD_API_KEY", "")
    if not key:
        print("EODHD_API_KEY not set — nothing to audit.")
        return

    frm = (date.today() - timedelta(days=args.days)).isoformat()
    to = date.today().isoformat()
    resp = requests.get(
        "https://eodhd.com/api/calendar/earnings",
        params={"from": frm, "to": to, "api_token": key, "fmt": "json"},
        timeout=30,
    )
    print(f"HTTP {resp.status_code} | window {frm}..{to}")
    resp.raise_for_status()
    rows = resp.json().get("earnings", [])
    us = [r for r in rows if str(r.get("code", "")).endswith(".US")]
    print(f"total rows {len(rows)} | US rows {len(us)}")
    if us:
        print("available keys:", sorted(us[0].keys()))

    print(f"\n{'code':14}{'actual':>12}{'estimate':>12}  {'report_date':12} {'date':12}")
    placeholders = nulls = reported = 0
    for r in us:
        actual, est = r.get("actual"), r.get("estimate")
        rd, d = r.get("report_date"), r.get("date")
        print(
            f"{str(r.get('code','')):14}{str(actual):>12}{str(est):>12}  {str(rd):12} {str(d):12}"
        )
        if actual is None:
            nulls += 1
        elif _is_zero(actual) and est not in (None,) and not _is_zero(est):
            placeholders += 1
        else:
            reported += 1

    print(
        f"\nSummary: {reported} look reported | {placeholders} actual==0 w/ non-zero estimate "
        f"(phantom-short candidates) | {nulls} null actual"
    )


def _is_zero(v) -> bool:
    try:
        return float(v) == 0.0
    except (TypeError, ValueError):
        return False


if __name__ == "__main__":
    main()
