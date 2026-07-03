"""scripts/probe_eodhd_universe.py -- CAPABILITY PROBE for the PIT-universe sprint.
REPORT ONLY: it measures what the existing EODHD key can serve; it does NOT judge,
register, or build anything. Writes results/eodhd_universe_probe.json. Uses `requests`
directly so HTTP status codes (200 / 402 / 403 / 404) are captured verbatim -- the
provider's _get_json swallows them. No fabrication: a failed probe records its status and
body snippet, never a guess.

Probes:
  (a) /exchange-symbol-list/US (active) and (?delisted=1): counts, fields, and Type
      breakdown (Common Stock vs ETF/Fund/ADR/other);
  (b) EOD coverage + volume for 5 known delisted names (BBBY, SIVB, FRC, TWTR, ATVI);
  (c) a historical market-cap endpoint: entitled (200) or NOT (402/403/404).

    BACKTEST_PRICE_SOURCE=eodhd venv/bin/python scripts/probe_eodhd_universe.py
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import requests

BASE = "https://eodhd.com/api"
DELISTED_SAMPLE = ["BBBY.US", "SIVB.US", "FRC.US", "TWTR.US", "ATVI.US"]
COMMON_TYPES = {"common stock"}
FUND_LIKE = {"etf", "fund", "mutual fund", "preferred stock", "adr", "index", "bond", "notes"}


def _get(url: str, params: dict) -> tuple:
    """Return (status_code|None, parsed_json|None, text_snippet)."""
    p = dict(params)
    p["api_token"] = os.getenv("EODHD_API_KEY", "")
    p["fmt"] = "json"
    try:
        r = requests.get(url, params=p, timeout=120)
    except requests.RequestException as e:
        return None, None, f"request error: {str(e)[:200]}"
    body = None
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body, r.text[:200]


def _summarize_symbol_list(rows) -> dict:
    if not isinstance(rows, list):
        return {"count": 0, "note": "no list payload"}
    fields = sorted({k for row in rows[:200] if isinstance(row, dict) for k in row.keys()})
    types = Counter(
        (str(r.get("Type") or r.get("type") or "unknown")).strip()
        for r in rows
        if isinstance(r, dict)
    )
    n_common = sum(v for k, v in types.items() if k.lower() in COMMON_TYPES)
    n_fundlike = sum(v for k, v in types.items() if k.lower() in FUND_LIKE)
    has_isin = sum(
        1 for r in rows[:500] if isinstance(r, dict) and (r.get("Isin") or r.get("ISIN"))
    )
    return {
        "count": len(rows),
        "fields": fields,
        "type_breakdown": dict(types.most_common(25)),
        "n_common_stock": n_common,
        "n_fund_like_etf_adr_etc": n_fundlike,
        "isin_present_in_first_500": has_isin,
        "sample_row": rows[0] if rows else None,
    }


def main() -> None:
    if not os.getenv("EODHD_API_KEY"):
        print("ERROR: EODHD_API_KEY not set; aborting (no fabrication).", file=sys.stderr)
        sys.exit(2)

    out = {
        "probed_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "REPORT ONLY -- capability probe for the PIT-universe sprint. Does not judge.",
        "endpoints_probed": {},
    }

    # (a) symbol lists ---------------------------------------------------------
    print("Probing exchange-symbol-list (active)...", file=sys.stderr)
    a_st, a_body, a_txt = _get(f"{BASE}/exchange-symbol-list/US", {})
    print("Probing exchange-symbol-list (delisted=1)...", file=sys.stderr)
    d_st, d_body, d_txt = _get(f"{BASE}/exchange-symbol-list/US", {"delisted": "1"})
    active = _summarize_symbol_list(a_body)
    delisted = _summarize_symbol_list(d_body)
    out["symbol_list"] = {
        "active": {"status": a_st, **active} if a_st == 200 else {"status": a_st, "body": a_txt},
        "delisted": (
            {"status": d_st, **delisted} if d_st == 200 else {"status": d_st, "body": d_txt}
        ),
        "combined_total": (
            (active.get("count", 0) + delisted.get("count", 0))
            if a_st == 200 and d_st == 200
            else None
        ),
        "combined_common_stock": (
            (active.get("n_common_stock", 0) + delisted.get("n_common_stock", 0))
            if a_st == 200 and d_st == 200
            else None
        ),
    }

    # (b) delisted-name EOD coverage + volume ----------------------------------
    eod = []
    for sym in DELISTED_SAMPLE:
        print(f"Probing EOD coverage for {sym}...", file=sys.stderr)
        st, body, txt = _get(
            f"{BASE}/eod/{sym}", {"from": "2005-01-01", "to": "2026-06-30", "order": "a"}
        )
        rec = {"symbol": sym, "status": st}
        if isinstance(body, list) and body:
            vols = [r.get("volume") for r in body if isinstance(r, dict)]
            vol_pop = sum(1 for v in vols if v not in (None, 0)) / max(1, len(vols))
            rec.update(
                {
                    "n_rows": len(body),
                    "first_date": body[0].get("date"),
                    "last_date": body[-1].get("date"),
                    "volume_populated_frac": round(vol_pop, 4),
                    "sample_last_row": body[-1],
                }
            )
        else:
            rec["note"] = "no EOD rows (status/body)"
            rec["body"] = txt
        eod.append(rec)
    out["delisted_eod_coverage"] = eod

    # (c) historical market-cap entitlement ------------------------------------
    print("Probing historical market-cap endpoint...", file=sys.stderr)
    mc_st, mc_body, mc_txt = _get(f"{BASE}/historical-market-cap/AAPL.US", {})
    entitled = mc_st == 200 and bool(mc_body)
    out["historical_market_cap"] = {
        "endpoint": "/historical-market-cap/AAPL.US",
        "status": mc_st,
        "entitled": entitled,
        "verdict": (
            "ENTITLED"
            if entitled
            else (
                "NOT ENTITLED (rank by dollar volume instead)"
                if mc_st in (402, 403, 404)
                else "unknown"
            )
        ),
        "body_snippet": None if entitled else mc_txt,
        "n_points": (
            (len(mc_body) if isinstance(mc_body, (list, dict)) else None) if entitled else None
        ),
    }

    os.makedirs("results", exist_ok=True)
    with open("results/eodhd_universe_probe.json", "w") as fh:
        json.dump(out, fh, indent=1)
    sl = out["symbol_list"]
    print(
        f"Wrote results/eodhd_universe_probe.json | active={sl['active'].get('count')} "
        f"delisted={sl['delisted'].get('count')} combined_common={sl.get('combined_common_stock')} "
        f"| market_cap={out['historical_market_cap']['verdict']}"
    )


if __name__ == "__main__":
    main()
