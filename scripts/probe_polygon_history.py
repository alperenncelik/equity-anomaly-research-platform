"""scripts/probe_polygon_history.py — measure how far back the Polygon plan
actually serves daily bars, and RECORD the answer before any lowbeta backtest.

Why this exists (pre-registration): lowbeta/params.py fixes the data-window
rule as "the longest span the plan serves, measured by THIS probe, run and
committed BEFORE the first backtest". Running the probe first — and writing
its JSON to results/ — makes the window choice auditable and immune to
after-the-fact cherry-picking.

Usage (repo root; needs POLYGON_API_KEY in .env / env):

    python scripts/probe_polygon_history.py --json results/polygon_history_probe.json

Probes SPY plus a few liquid names, stepping year starts backward until the
API returns no bars. No fabrication: HTTP errors are reported as errors, an
empty result is reported as empty — the earliest CONFIRMED bar is the answer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from connectors.polygon_connector import PolygonClient  # noqa: E402

PROBE_TICKERS = ["SPY", "AAPL", "JPM", "XOM"]
YEARS_BACK = list(range(2005, date.today().year + 1))


def probe_ticker(client: PolygonClient, ticker: str) -> dict:
    """Earliest confirmed daily bar for `ticker` (first Jan-anchored window that
    returns data, then the first bar inside it)."""
    import requests

    denied_years: list[int] = []
    for year in YEARS_BACK:
        start, end = f"{year}-01-01", f"{year}-06-30"
        url = (
            f"{client.base_url}/v2/aggs/ticker/{ticker}/range/1/day/{start}/{end}"
            f"?adjusted=true&sort=asc&limit=5&apiKey={client.api_key}"
        )
        try:
            resp = requests.get(url, timeout=client.timeout)
            # A 403 NOT_AUTHORIZED on an old window means "outside the plan's
            # entitlement", not a dead key: keep stepping forward to find the
            # first year the plan actually serves.
            if resp.status_code == 403:
                denied_years.append(year)
                continue
            resp.raise_for_status()
            results = resp.json().get("results") or []
        except Exception as e:  # report, never guess
            return {"ticker": ticker, "error": f"{type(e).__name__}: {e}", "year_probed": year}
        if results:
            first_ms = results[0].get("t")
            first = (
                datetime.fromtimestamp(first_ms / 1000, tz=timezone.utc).date().isoformat()
                if first_ms
                else None
            )
            row = {"ticker": ticker, "earliest_confirmed_bar": first, "probe_window": start}
            if denied_years:
                row["plan_denied_through_year"] = max(denied_years)
            return row
    if denied_years and len(denied_years) == len(YEARS_BACK):
        return {
            "ticker": ticker,
            "error": "403 NOT_AUTHORIZED on every probed window (dead key or no entitlement)",
        }
    return {"ticker": ticker, "earliest_confirmed_bar": None, "note": "no data in any window"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", default=None, help="write the probe record to this path")
    args = ap.parse_args()

    client = PolygonClient()
    if not client.api_key:
        print("POLYGON_API_KEY not set — cannot probe (reported, not guessed).")
        return 2

    rows = [probe_ticker(client, tk) for tk in PROBE_TICKERS]
    earliest = [r["earliest_confirmed_bar"] for r in rows if r.get("earliest_confirmed_bar")]
    # The registered window start = the LATEST of the per-ticker earliest bars
    # (every probe name must have data), floored at the program's 2022 default
    # only if the plan serves less than that.
    window_start = max(earliest) if earliest else None

    record = {
        "probed_at": datetime.now(tz=timezone.utc).isoformat(),
        "tickers": rows,
        "registered_window_start_rule": (
            "max(per-ticker earliest confirmed bar); if later than 2022-01-01, "
            "fall back to 2022-01-01 per lowbeta/params.py"
        ),
        "registered_window_start": (
            window_start
            if window_start is not None and window_start <= "2022-01-01"
            else "2022-01-01"
        ),
    }

    print(json.dumps(record, indent=2))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=2)
        print(f"\nwritten → {args.json} (commit this BEFORE the first lowbeta run)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
