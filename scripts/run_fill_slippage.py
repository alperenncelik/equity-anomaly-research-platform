"""scripts/run_fill_slippage.py -- EXPLORATORY realized execution-cost from live GP paper fills.

READ-ONLY. Reads our own live GP paper fills (Alpaca FILL activities REST -- the same read-only
source scripts/diagnose_account.py uses) and reference prices (EODHD daily OPEN / prior CLOSE, plus
the journal's decision-time entry price if present), then measures realized slippage in bps to
calibrate whether the microlite ~15.2 bps cost assumption is realistic. Sends NO orders, mutates NO
live path. NOT a registered trial; no DSR / GO-NO-GO. qualfactor/ + peadmc/ + ledger + params +
live trading paths untouched. Reproduce:
    python scripts/run_fill_slippage.py --json results/live_fill_slippage.json
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from diag.fillcost import build_fill_slippage_report  # noqa: E402
from diag.refprice import ReferenceResolver  # noqa: E402

REPRODUCE = "python scripts/run_fill_slippage.py --json results/live_fill_slippage.json"
DEFAULT_JSON = "results/live_fill_slippage.json"
DEFAULT_SINCE = "2026-07-08"  # captures the 2026-07-09 GP rebalance + any later fills
_ET = ZoneInfo("America/New_York")


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def _fetch_fill_activities(since: datetime) -> list:
    """Read FILL activities via the read-only Alpaca REST endpoint (paginated). Never sends orders."""
    paper = os.getenv("ALPACA_PAPER", "true").lower() != "false"
    base = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
    try:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    headers = {
        "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
    }
    out, page_token = [], None
    for _ in range(50):  # safety bound
        params = {"after": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "page_size": 100, "direction": "asc"}
        if page_token:
            params["page_token"] = page_token
        req = urllib.request.Request(f"{base}/v2/account/activities/FILL?{urllib.parse.urlencode(params)}", headers=headers)
        with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
            batch = json.loads(r.read().decode())
        if not batch:
            break
        out.extend(batch)
        if len(batch) < 100:
            break
        page_token = batch[-1].get("id")
    return out


def _trading_date(iso_utc: str) -> str | None:
    if not iso_utc:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ET).date().isoformat()  # US market calendar date of the fill


def _activities_from_prior_json(path: str) -> list:
    """Rebuild activity-shaped fill dicts from a prior run's captured per-fill rows (the REAL fills;
    only the reference prices were re-resolved). Lets the corrected measurement reproduce offline."""
    with open(path) as f:
        prior = json.load(f)
    out = []
    for r in prior.get("per_fill", []):
        out.append({
            "symbol": r.get("symbol"),
            "side": r.get("raw_side") or r.get("side"),
            "qty": r.get("qty"),
            "price": r.get("fill_price"),
            "transaction_time": r.get("transaction_time"),
        })
    return out


def _decision_prices(journal) -> dict:
    """{symbol: decision-time entry price} from the journal's GP observations, if any."""
    out: dict = {}
    try:
        for obs in journal.export_observations():
            strat = str(obs.get("strategy") or obs.get("strategy_tag") or "").lower()
            if "gp" not in strat:
                continue
            tk, px = obs.get("ticker"), obs.get("entry_price")
            if tk and isinstance(px, (int, float)) and not isinstance(px, bool):
                out[str(tk)] = float(px)  # one open per name for the rebalance
    except Exception:
        return {}
    return out


def _enrich(activities: list, resolver: ReferenceResolver, decision_by_symbol: dict) -> list:
    """Attach reference prices (driven by the FILL DATE, with an explicit reason) to each fill.
    Resolved once per (symbol, fill_date); the resolver caches the fetched bars durably."""
    ref_cache: dict = {}
    fills = []
    for a in activities:
        sym = a.get("symbol")
        qty = a.get("qty")
        price = a.get("price")
        tt = a.get("transaction_time")
        if not sym or price is None:
            continue
        fill_date = _trading_date(tt)
        key = (sym, fill_date)
        if key not in ref_cache:
            ref_cache[key] = resolver.resolve(sym, fill_date)
        ref = ref_cache[key]
        try:
            notional = abs(float(qty) * float(price))
        except (TypeError, ValueError):
            notional = None
        fills.append({
            "symbol": sym,
            "side": a.get("side"),
            "qty": qty,
            "price": price,
            "notional": notional,
            "transaction_time": tt,
            "fill_date": fill_date,
            "ref_open": ref["ref_open"],
            "ref_prior_close": ref["ref_prior_close"],
            "ref_decision": decision_by_symbol.get(sym),
            "reference_reason": ref["reference_reason"],
            "reference_request": ref["reference_request"],
        })
    return fills


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    from analytics.trade_journal import get_journal

    ap = argparse.ArgumentParser(description="Exploratory realized execution-cost from live GP paper fills (read-only)")
    ap.add_argument("--since", default=DEFAULT_SINCE, help="ISO date; read fills at/after this")
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--replay-fills", default=None,
                    help="Re-resolve references from a prior JSON's captured fills (offline; Alpaca paper creds rotate/expire).")
    args = ap.parse_args()

    if args.replay_fills:
        activities = _activities_from_prior_json(args.replay_fills)
        source = f"replayed fills from {args.replay_fills} + eodhd_daily_open/prior_close"
        window = {"replay_fills": args.replay_fills}
        print(f"Replaying {len(activities)} captured fills from {args.replay_fills} (offline; re-resolving references).")
    else:
        since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc) - timedelta(days=1)
        try:
            activities = _fetch_fill_activities(since)
        except Exception as e:
            print(f"Could not read Alpaca FILL activities (read-only): {e}")
            return 1
        source = "alpaca_paper_fill_activities + eodhd_daily_open/prior_close"
        window = {"since": args.since}
        print(f"Read {len(activities)} FILL activities at/after {args.since} (read-only).")

    resolver = ReferenceResolver()  # EODHD raw open/prior-close, fill-date-driven, reason-surfacing
    decision_by_symbol = _decision_prices(get_journal())
    fills = _enrich(activities, resolver, decision_by_symbol)

    payload = build_fill_slippage_report(
        fills,
        source=source,
        window=window,
        reproduce=REPRODUCE,
        git_commit=_git_commit(),
    )

    os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
    with open(args.json, "w") as f:
        json.dump(payload, f, indent=1)

    h = payload["headline"]
    print("\n" + "=" * 72)
    print("REALIZED EXECUTION-COST FROM LIVE GP PAPER FILLS (exploratory, read-only, LOWER BOUND)")
    ra = payload["reference_availability"]
    print(f"  fills: {payload['n_fills']}  refs with open: {ra['n_with_open']}  missing: {ra['n_missing_open']}  by_reason: {ra['by_reason']}")
    ft = payload["fill_timing"]
    print(f"  fill timing: {ft['n_at_market_open']} at open, {ft['n_after_open']} later (by_date {ft['by_fill_date']})")
    for side in ("buy", "sell", "all"):
        s = payload["summary"][side]["vs_open"]
        print(f"  {side:>4} vs open (all): n={s['count']:<3} median={s['median']} nw={s['notional_weighted']}")
    print(f"  EXECUTION (at-open only) one-way nw vs open: {h['measured_one_way_bps_vs_open_at_market_open_notional_weighted']} (n={h['n_fills_at_market_open']})  round-trip: {h['implied_round_trip_bps']}")
    print(f"  full-sample nw vs open (incl. intraday drift): {h['full_sample_one_way_bps_vs_open_notional_weighted']}")
    print(f"  vs microlite {h['microlite_model_bps_one_way']} bps -> {h['verdict_microlite_model_vs_measured']}")
    print(f"\nCONCLUSION: {payload['conclusion']}\n\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
