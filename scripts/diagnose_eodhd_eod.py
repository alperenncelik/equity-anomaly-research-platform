"""scripts/diagnose_eodhd_eod.py -- EODHD EOD-price + earnings-history
CAPABILITY PROBE, run BEFORE any provider code or replication backtest.

The EOD price entitlement was just purchased; the connector docstring still
says the plan is calendar-only, and the API may have changed since it was
written. This probe verifies, with the existing EODHD_API_KEY:

  (a) /api/eod/AAPL.US for a 2016 window and a 1995 window -- entitlement
      depth and response schema (expected fields: date, open, high, low,
      close, adjusted_close, volume);
  (b) /api/eod/BBBY.US (delisted May 2023) -- delisted-name coverage;
  (c) /api/calendar/earnings?symbols=AAPL.US for 2016..2017 -- the earnings
      history endpoint still works, and which fields are populated that far
      back;
  (d) /api/user -- the plan name on record (no personal fields kept).

No fabrication: HTTP errors, empty bodies and missing fields are REPORTED,
never guessed. Findings print to stdout and are written to the --json path
(commit results/eodhd_capability_probe.json BEFORE building the provider).

Run:  python scripts/diagnose_eodhd_eod.py --json results/eodhd_capability_probe.json
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

load_dotenv()

BASE = "https://eodhd.com/api"
EXPECTED_EOD_FIELDS = ["date", "open", "high", "low", "close", "adjusted_close", "volume"]


def _get(url: str, params: dict, key: str, timeout: int = 20) -> dict:
    """One probe request -> {status, rows|body_snippet|error}. Never raises."""
    try:
        r = requests.get(url, params={**params, "api_token": key}, timeout=timeout)
    except requests.exceptions.RequestException as e:
        return {"error": f"{type(e).__name__}: {e}"}
    out: dict = {"status": int(r.status_code)}
    if r.status_code != 200:
        out["body_snippet"] = r.text[:200]
        return out
    try:
        out["rows"] = r.json()
    except ValueError:
        out["error"] = "non-JSON 200 response"
        out["body_snippet"] = r.text[:200]
    return out


def probe_eod(key: str, symbol: str, frm: str, to: str) -> dict:
    res = _get(f"{BASE}/eod/{symbol}", {"from": frm, "to": to, "fmt": "json"}, key)
    rec: dict = {"symbol": symbol, "window": [frm, to], "status": res.get("status")}
    if "error" in res:
        rec["error"] = res["error"]
    if "body_snippet" in res:
        rec["body_snippet"] = res["body_snippet"]
    rows = res.get("rows")
    if isinstance(rows, list):
        rec["n_rows"] = len(rows)
        if rows:
            first, last = rows[0], rows[-1]
            rec["first_date"] = first.get("date")
            rec["last_date"] = last.get("date")
            rec["fields"] = sorted(first.keys())
            rec["expected_fields_present"] = {
                f: (f in first and first.get(f) is not None) for f in EXPECTED_EOD_FIELDS
            }
            rec["sample_first_row"] = first
    elif rows is not None:
        rec["unexpected_payload_type"] = type(rows).__name__
    return rec


def probe_earnings_history(key: str, symbol: str, frm: str, to: str) -> dict:
    res = _get(
        f"{BASE}/calendar/earnings",
        {"symbols": symbol, "from": frm, "to": to, "fmt": "json"},
        key,
    )
    rec: dict = {"symbol": symbol, "window": [frm, to], "status": res.get("status")}
    if "error" in res:
        rec["error"] = res["error"]
    if "body_snippet" in res:
        rec["body_snippet"] = res["body_snippet"]
    payload = res.get("rows")
    rows = payload.get("earnings", []) if isinstance(payload, dict) else None
    if rows is None:
        if payload is not None:
            rec["unexpected_payload_type"] = type(payload).__name__
        return rec
    rec["n_rows"] = len(rows)
    if rows:
        fields = ("actual", "estimate", "report_date", "before_after_market", "date", "code")
        rec["field_nonnull_counts"] = {
            f: sum(1 for r in rows if r.get(f) not in (None, "", "NA")) for f in fields
        }
        rec["fields_seen"] = sorted({k for r in rows for k in r.keys()})
        rec["sample_first_row"] = rows[0]
        rec["sample_last_row"] = rows[-1]
    return rec


def probe_plan(key: str) -> dict:
    """Plan on record; personal fields (name/email) deliberately NOT kept."""
    res = _get(f"{BASE}/user", {"fmt": "json"}, key)
    rec: dict = {"status": res.get("status")}
    if "error" in res:
        rec["error"] = res["error"]
    payload = res.get("rows")
    if isinstance(payload, dict):
        for k in ("subscriptionType", "subscriptionMode", "dailyRateLimit", "apiRequests"):
            if k in payload:
                rec[k] = payload[k]
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", default=None, help="write the probe record to this path")
    args = ap.parse_args()

    key = os.getenv("EODHD_API_KEY", "")
    if not key:
        print("EODHD_API_KEY not set -- cannot probe (reported, not guessed).")
        return 2

    record = {
        "probed_at": datetime.now(tz=timezone.utc).isoformat(),
        "plan": probe_plan(key),
        "eod": [
            probe_eod(key, "AAPL.US", "2016-01-01", "2016-12-31"),
            probe_eod(key, "AAPL.US", "1995-01-01", "1995-12-31"),
            probe_eod(key, "BBBY.US", "2022-01-01", "2023-12-31"),  # delisted May 2023
        ],
        "earnings_history": [
            probe_earnings_history(key, "AAPL.US", "2016-01-01", "2017-12-31"),
        ],
        "notes": [
            "status 200 + rows -> entitled; 402/403 -> not in plan; 401 -> bad token",
            "BBBY delisted 2023-05; a last_date near it confirms delisted coverage",
            "no fabrication: errors and empty windows reported as-is",
        ],
    }

    print(json.dumps(record, indent=2))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=1)
        print(f"\nwritten -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
