"""
diagnose_eodhd.py — pinpoint why EODHD fails.

Prints the exact HTTP status + response body for the two EODHD endpoints
this project touches:
  1. /api/eod/AAPL.US        (what test_all.py checks — basic EOD access)
  2. /api/calendar/earnings  (what strategies/pead_strategy.py actually uses)
  3. /api/user               (your plan + remaining daily API calls)

Run:  python scripts/diagnose_eodhd.py
"""

import os
from datetime import date, timedelta

import requests
from dotenv import load_dotenv

load_dotenv()

KEY = os.getenv("EODHD_API_KEY", "")
print("EODHD_API_KEY present:", bool(KEY), "| length:", len(KEY))
print("-" * 60)


def probe(label: str, url: str, params: dict):
    try:
        r = requests.get(url, params={**params, "api_token": KEY}, timeout=15)
        body = r.text[:400]
        print(f"[{label}] HTTP {r.status_code}")
        print(f"   body: {body}")
    except Exception as e:
        print(f"[{label}] EXCEPTION: {e}")
    print("-" * 60)


probe("EOD AAPL.US", "https://eodhd.com/api/eod/AAPL.US", {"fmt": "json", "order": "d", "limit": 1})

frm = (date.today() - timedelta(days=5)).isoformat()
to = date.today().isoformat()
probe(
    "CALENDAR earnings",
    "https://eodhd.com/api/calendar/earnings",
    {"from": frm, "to": to, "fmt": "json"},
)

probe("USER / plan", "https://eodhd.com/api/user", {"fmt": "json"})

print("Reading the result:")
print("  200  -> endpoint works on your plan")
print("  401  -> invalid/expired api_token")
print("  402/403 -> token valid but this endpoint isn't in your plan")
print("  429  -> daily API-call limit reached (free tier = 20/day)")
