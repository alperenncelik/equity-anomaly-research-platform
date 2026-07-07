"""scripts/diagnose_eodhd_fundamentals.py -- EODHD FUNDAMENTALS depth/quality
PROBE, run BEFORE registering any cross-sectional quality factor.

For a sample of tickers it reports, using the existing EODHD_API_KEY and the
OFFLINE connector method EODHDClient.get_fundamentals_history:

  * how many quarterly rows exist and the earliest/latest fiscal period;
  * the % of rows carrying a REAL filing_date vs those that would fall back to
    the labelled period_end+lag PROXY (fundamentals_reporting_lag_days);
  * per-line-item coverage (how many quarters have a non-null total_revenue /
    cost_of_revenue / gross_profit / total_assets / shares_outstanding) so we
    can judge whether a gross-profitability factor is even feasible.

READ-ONLY: no writes, no broker, no fabrication. HTTP errors / empty coverage
are reported as-is (a ticker with no quarterly data shows n_quarters=0). The
summarize() core is pure and unit-tested network-free.

Run:  python scripts/diagnose_eodhd_fundamentals.py --json results/eodhd_fundamentals_probe.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

# Runnable from the repo root without PYTHONPATH=. (offline script convenience).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Line items a downstream quality/gross-profitability factor needs.
LINE_ITEMS = (
    "total_revenue",
    "cost_of_revenue",
    "gross_profit",
    "total_assets",
    "shares_outstanding",
)

# A small, deliberately mixed sample: mega-caps + a delisted name (PIT coverage).
DEFAULT_TICKERS = ("AAPL", "MSFT", "XOM", "BBBY")


def summarize(ticker: str, rows: list[dict]) -> dict:
    """Pure per-ticker summary of get_fundamentals_history() output. No network."""
    n = len(rows)
    with_filing = sum(1 for r in rows if r.get("filing_date"))
    proxy_needed = sum(1 for r in rows if r.get("filing_date_missing"))
    periods = sorted(str(r.get("period_end_date")) for r in rows if r.get("period_end_date"))
    coverage = {item: sum(1 for r in rows if r.get(item) is not None) for item in LINE_ITEMS}
    return {
        "ticker": ticker,
        "n_quarters": n,
        "with_real_filing_date": with_filing,
        "proxy_needed": proxy_needed,
        "pct_real_filing_date": round(with_filing / n, 4) if n else None,
        "earliest_period": periods[0] if periods else None,
        "latest_period": periods[-1] if periods else None,
        "line_item_coverage": coverage,
        "missing_line_items": [item for item in LINE_ITEMS if coverage[item] == 0],
        "sample_first_row": rows[0] if rows else None,
        "sample_last_row": rows[-1] if rows else None,
    }


def probe(client, ticker: str) -> dict:
    """Fetch + summarize one ticker. Never raises (connector degrades to [])."""
    try:
        rows = client.get_fundamentals_history(ticker)
    except Exception as e:  # defensive; the connector already catches its own
        return {"ticker": ticker, "error": f"{type(e).__name__}: {e}", "n_quarters": 0}
    return summarize(ticker, rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Probe EODHD fundamentals depth/quality (read-only).")
    ap.add_argument(
        "--tickers",
        default=",".join(DEFAULT_TICKERS),
        help="comma-separated symbols (default: a mixed mega-cap + delisted sample)",
    )
    ap.add_argument("--json", default=None, help="write the probe record to this path")
    args = ap.parse_args(argv)

    from dotenv import load_dotenv

    load_dotenv()
    key = os.getenv("EODHD_API_KEY", "")
    if not key:
        print("EODHD_API_KEY not set -- cannot probe (reported, not guessed).")
        return 2

    from config.settings import get_settings
    from connectors.eodhd_connector import EODHDClient

    client = EODHDClient(api_key=key)
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    record = {
        "probed_at": datetime.now(tz=timezone.utc).isoformat(),
        "reporting_lag_days": int(get_settings().fundamentals_reporting_lag_days),
        "line_items_checked": list(LINE_ITEMS),
        "per_ticker": [probe(client, t) for t in tickers],
        "notes": [
            "pct_real_filing_date < 1.0 -> some quarters use the labelled period_end+lag proxy",
            "missing_line_items non-empty -> a gross-profitability factor may be infeasible",
            "n_quarters=0 -> no quarterly Financials (plan/coverage); reported, not fabricated",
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
