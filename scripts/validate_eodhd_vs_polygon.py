"""scripts/validate_eodhd_vs_polygon.py -- cross-validate EODHD adjusted
closes against Polygon (the TRUST GATE before any EODHD-priced backtest).

For ~40 diverse universe names + SPY over a window, compare per-date adjusted
closes from both sources:
  * per-name max absolute relative diff on common dates;
  * count of common dates with |rel diff| > 10 bps;
  * date-coverage asymmetry (dates only one source has);
  * split-day alignment: on days where EODHD's raw-close/adj-close adjustment
    factor jumps (> 5 pct -- split-like), the two sources' DAILY RETURNS must
    agree (a mis-timed split adjustment in one source shows up as a huge
    one-day return divergence).

The EODHD side goes through the committed EODHDPriceProvider.get_bars_asof and
uses its ACTIVE-MODE `adj_close` (--adjustment): the FIRST run used the default
adjusted_close (total_return) and FAILED because EODHD total-return differs
from Polygon's split-only adjusted=true by the cumulated dividend. This is the
LIKE-FOR-LIKE re-run: --adjustment split_only back-adjusts EODHD by splits only
(dividends kept), the same convention as Polygon, so dividend payers should now
match near-zero.

A name is flagged SYSTEMATIC DIVERGENCE (pre-declared here, before any output;
IDENTICAL bars to the first run) when: max |rel diff| > 1 pct, OR > 5 pct of
common dates differ by more than 10 bps, OR any split-like day misaligns by
> 1 pct of return. Any flagged name -> validation FAILS and the program STOPS
(reported, not patched). No fabrication: fetch errors are reported per name.

Run (repo root, POLYGON_API_KEY + EODHD_API_KEY in .env):

    python scripts/validate_eodhd_vs_polygon.py \
        --start 2022-01-01 --end 2026-06-30 --adjustment split_only \
        --json results/eodhd_vs_polygon_validation_splitonly.json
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

import requests  # noqa: E402

from connectors.eodhd_connector import EODHDPriceProvider  # noqa: E402
from connectors.polygon_connector import PolygonClient  # noqa: E402
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402

# Pre-declared systematic-divergence bars (fixed before any output is seen)
MAX_REL_DIFF_BAR = 0.01  # 1 pct on any common date
GT10BPS_FRAC_BAR = 0.05  # > 5 pct of common dates beyond 10 bps
SPLIT_RET_DIVERGENCE_BAR = 0.01  # split-day daily-return mismatch > 1 pct
SPLIT_FACTOR_JUMP = 0.05  # adjustment-factor jump that marks a split-like day

N_NAMES = 40
FORCED = ["AAPL", "NVDA", "TSLA", "GOOGL", "AMZN"]  # known splitters, forced in


def pick_names(universe: list[str], n: int) -> list[str]:
    """Deterministic diverse pick: alphabetical stride across the universe,
    plus a forced set of known split names."""
    uni = sorted(set(universe))
    stride = max(1, len(uni) // n)
    picked = uni[::stride][:n]
    for tk in FORCED:
        if tk in uni and tk not in picked:
            picked.append(tk)
    return picked


def fetch_polygon_dated(client: PolygonClient, ticker: str, frm: str, to: str) -> dict:
    """Dated adjusted closes straight from the Polygon aggs endpoint (the
    connector's list API is undated; validation needs dates). -> {date: close}
    or {'error': ...}."""
    url = (
        f"{client.base_url}/v2/aggs/ticker/{ticker}/range/1/day/{frm}/{to}"
        f"?adjusted=true&sort=asc&limit=50000&apiKey={client.api_key}"
    )
    try:
        resp = requests.get(url, timeout=client.timeout)
        resp.raise_for_status()
        rows = resp.json().get("results") or []
    except Exception as e:  # report, never guess
        return {"error": f"{type(e).__name__}: {e}"}
    out = {}
    for r in rows:
        t_ms = r.get("t")
        c = r.get("c")
        if t_ms is None or c is None:
            continue
        d = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc).date().isoformat()
        out[d] = float(c)
    return {"closes": out}


def fetch_eodhd_dated(provider: EODHDPriceProvider, ticker: str, end: str, n_days: int) -> dict:
    """Dated ACTIVE-MODE adjusted closes + adjustment factors THROUGH THE
    COMMITTED PROVIDER CODE PATH (get_bars_asof), so the validation exercises
    exactly what a backtest would use. `adj_close` is split_only or
    total_return per the provider's mode; the factor raw_close/adj_close is the
    split factor (split_only) or the split+dividend factor (total_return),
    either way a jump marks a split-like day for the alignment check."""
    bars = provider.get_bars_asof(ticker, end, lookback_days=n_days)
    if not bars:
        return {"error": "no bars returned"}
    closes, factors = {}, {}
    for b in bars:
        d, adj, raw = b.get("date"), b.get("adj_close"), b.get("close")
        if d is None or adj is None:
            continue
        closes[d] = float(adj)
        if raw and adj:
            factors[d] = float(raw) / float(adj)
    return {"closes": closes, "factors": factors}


def compare_name(poly: dict, eod: dict, frm: str, to: str) -> dict:
    p, e = poly["closes"], eod["closes"]
    win = lambda d: frm <= d <= to  # noqa: E731
    pd_, ed_ = {d for d in p if win(d)}, {d for d in e if win(d)}
    common = sorted(pd_ & ed_)
    rec: dict = {
        "n_common_dates": len(common),
        "n_only_polygon": len(pd_ - ed_),
        "n_only_eodhd": len(ed_ - pd_),
    }
    if not common:
        rec["error"] = "no common dates in window"
        rec["systematic_divergence"] = True
        return rec

    diffs = {d: abs(e[d] / p[d] - 1.0) for d in common if p[d] > 0}
    worst = sorted(diffs.items(), key=lambda kv: -kv[1])[:3]
    n_gt = sum(1 for v in diffs.values() if v > 0.001)
    rec["max_abs_rel_diff"] = max(diffs.values())
    rec["n_gt_10bps"] = n_gt
    rec["frac_gt_10bps"] = n_gt / len(diffs)
    rec["worst_dates"] = [{"date": d, "rel_diff": v} for d, v in worst]

    # split-day alignment: factor jump in EODHD -> compare daily returns
    factors = eod.get("factors", {})
    split_days: list[dict] = []
    misaligned = 0
    for i in range(1, len(common)):
        d0, d1 = common[i - 1], common[i]
        f0, f1 = factors.get(d0), factors.get(d1)
        if not f0 or not f1:
            continue
        if abs(f1 / f0 - 1.0) <= SPLIT_FACTOR_JUMP:
            continue
        r_p = p[d1] / p[d0] - 1.0
        r_e = e[d1] / e[d0] - 1.0
        gap = abs(r_p - r_e)
        ok = gap <= SPLIT_RET_DIVERGENCE_BAR
        if not ok:
            misaligned += 1
        split_days.append(
            {
                "date": d1,
                "factor_jump": f1 / f0,
                "ret_polygon": r_p,
                "ret_eodhd": r_e,
                "aligned": ok,
            }
        )
    rec["split_like_days"] = split_days
    rec["n_split_days_misaligned"] = misaligned

    rec["systematic_divergence"] = bool(
        rec["max_abs_rel_diff"] > MAX_REL_DIFF_BAR
        or rec["frac_gt_10bps"] > GT10BPS_FRAC_BAR
        or misaligned > 0
    )
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--n-names", type=int, default=N_NAMES)
    ap.add_argument(
        "--adjustment",
        choices=["split_only", "total_return"],
        default="split_only",
        help="EODHD adjustment mode (split_only = like-for-like vs Polygon)",
    )
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    poly_client = PolygonClient()
    eod_provider = EODHDPriceProvider(adjustment=args.adjustment)
    names = pick_names(load_universe(args.universe_file), args.n_names)
    if "SPY" not in names:
        names.append("SPY")

    # enough trading days to cover the window through the provider path
    span_days = (date.fromisoformat(args.end) - date.fromisoformat(args.start)).days
    n_days = int(span_days * 0.72) + 40  # ~trading days + buffer

    per_name: dict[str, dict] = {}
    for i, tk in enumerate(names):
        poly = fetch_polygon_dated(poly_client, tk, args.start, args.end)
        eod = fetch_eodhd_dated(eod_provider, tk, args.end, n_days)
        if "error" in poly or "error" in eod:
            per_name[tk] = {
                "fetch_error": {
                    "polygon": poly.get("error"),
                    "eodhd": eod.get("error"),
                },
                "systematic_divergence": True,  # cannot be trusted unverified
            }
        else:
            per_name[tk] = compare_name(poly, eod, args.start, args.end)
        r = per_name[tk]
        print(
            f"[{i + 1:>2}/{len(names)}] {tk:>6}: common={r.get('n_common_dates', 0):>5} "
            f"maxdiff={r.get('max_abs_rel_diff', float('nan')):.6f} "
            f">10bps={r.get('n_gt_10bps', 'n/a')} "
            f"split_mis={r.get('n_split_days_misaligned', 'n/a')} "
            f"flag={r.get('systematic_divergence')}"
        )

    flagged = sorted(tk for tk, r in per_name.items() if r.get("systematic_divergence"))
    summary = {
        "n_names": len(names),
        "n_flagged": len(flagged),
        "flagged_names": flagged,
        "validation": "FAIL - STOP (systematic divergence)" if flagged else "PASS",
        "eodhd_adjustment": args.adjustment,
        "polygon_adjustment": "split_only (adjusted=true)",
        "bars": {
            "max_rel_diff": MAX_REL_DIFF_BAR,
            "frac_gt_10bps": GT10BPS_FRAC_BAR,
            "split_ret_divergence": SPLIT_RET_DIVERGENCE_BAR,
            "split_factor_jump": SPLIT_FACTOR_JUMP,
        },
    }
    record = {
        "validated_at": datetime.now(tz=timezone.utc).isoformat(),
        "window": [args.start, args.end],
        "eodhd_adjustment": args.adjustment,
        "summary": summary,
        "per_name": per_name,
    }

    print("-" * 72)
    print(f"EODHD adjustment: {args.adjustment} vs Polygon adjusted=true (split-only)")
    print(f"VALIDATION: {summary['validation']} | flagged: {flagged or 'none'}")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(record, f, indent=1)
        print(f"written -> {args.json}")
    return 0 if not flagged else 1


if __name__ == "__main__":
    raise SystemExit(main())
