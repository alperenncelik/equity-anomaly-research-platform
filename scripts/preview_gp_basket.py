"""scripts/preview_gp_basket.py -- OFFLINE, read-only preview of today's LIVE GP book.

Runs the SAME computation as strategies.gp_live.build_gp_signals (the FROZEN
qualfactor definition + the committed universe + cached current EODHD fundamentals)
and prints the intended dollar-neutral quality basket: long leg / short leg names
with GP ranks, weights and sectors, per-sector counts, and gross/net
(dollar-neutrality) checks.

Places NOTHING: no broker import, no orders. Use it to eyeball the basket now,
without waiting for the first-trading-day rebalance. Runnable locally (venv +
EODHD_API_KEY) and on the server on-demand:

    python scripts/preview_gp_basket.py [--capital 100000] [--today 2026-07-08] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from config.settings import get_settings  # noqa: E402


def _fmt_gp(v) -> str:
    return f"{v:8.3f}" if isinstance(v, (int, float)) else f"{'n/a':>8}"


def format_basket_report(
    signals: list[dict],
    gp_scores: dict[str, float],
    sectors: dict[str, str | None],
    capital: float,
    universe_n: int,
    ranked_n: int,
    as_of: str | None,
) -> str:
    """PURE: render the GP basket + sanity checks. No network. Long leg sorted by GP
    descending, short leg ascending; per-sector counts and gross/net reported."""
    longs = sorted(
        (s for s in signals if s["side"] == "long"),
        key=lambda s: (-gp_scores.get(s["ticker"], float("-inf")), s["ticker"]),
    )
    shorts = sorted(
        (s for s in signals if s["side"] == "short"),
        key=lambda s: (gp_scores.get(s["ticker"], float("inf")), s["ticker"]),
    )
    # size_usd is a POSITIVE magnitude; `side` carries direction (codebase convention).
    # Sign by SIDE via abs() so a mis-signed size_usd can never double-negate the net.
    gross = sum(abs(float(s["size_usd"])) for s in signals)
    net = sum(abs(float(s["size_usd"])) * (1 if s["side"] == "long" else -1) for s in signals)
    sec_long = Counter((sectors.get(s["ticker"]) or "Unknown") for s in longs)
    sec_short = Counter((sectors.get(s["ticker"]) or "Unknown") for s in shorts)

    lines = [
        "=" * 88,
        "GP quality book preview  (DRY-RUN -- no orders placed)",
        f"universe as_of {as_of or '?'} | universe={universe_n} | ranked (valid GP)={ranked_n} "
        f"| basket={len(signals)} ({len(longs)} long / {len(shorts)} short)",
        f"gross=${gross:,.0f} ({(gross / capital * 100) if capital else 0:.0f}% of ${capital:,.0f}) "
        f"| net=${net:,.0f}  (dollar-neutral: net should be ~ $0)",
        "=" * 88,
    ]

    def _leg(title, rows):
        out = [title, f"  {'rank':>4} {'ticker':<8} {'GP':>8} {'weight':>8} {'size$':>10}  sector"]
        for i, s in enumerate(rows, 1):
            t = s["ticker"]
            out.append(
                f"  {i:>4} {t:<8} {_fmt_gp(gp_scores.get(t))} {float(s['weight']):>8.4f} "
                f"{float(s['size_usd']):>10,.0f}  {sectors.get(t) or 'Unknown'}"
            )
        return out

    lines += _leg("LONG leg (highest GP):", longs)
    lines.append("")
    lines += _leg("SHORT leg (lowest GP):", shorts)
    lines.append("")
    lines.append("Per-sector counts (long / short):")
    for sec in sorted(set(sec_long) | set(sec_short)):
        lines.append(f"  {sec:<26} {sec_long.get(sec, 0):>3} / {sec_short.get(sec, 0):>3}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Preview today's live GP basket (offline, no orders).")
    ap.add_argument(
        "--capital", type=float, default=None, help="book notional (default: status equity)"
    )
    ap.add_argument("--today", default=None, help="as-of date (default: today)")
    ap.add_argument("--json", default=None, help="also write the basket to this path")
    args = ap.parse_args(argv)

    s = get_settings()
    if not os.getenv("EODHD_API_KEY"):
        print("EODHD_API_KEY not set -- cannot fetch fundamentals (reported, not guessed).")
        return 2
    capital = (
        float(args.capital) if args.capital is not None else float(s.status_starting_equity_usd)
    )
    today = args.today or date.today().isoformat()

    from connectors.eodhd_connector import EODHDClient
    from connectors.market_data import get_market_data_service
    from qualfactor.signal import gross_profitability
    from strategies.gp_live import (
        current_universe,
        current_universe_sectors,
        load_live_fundamentals,
        load_live_sectors,
        run_gp_strategy,
    )

    universe = current_universe()
    if not universe:
        print(f"empty universe ({s.live_universe_path}) -- nothing to preview.")
        return 1

    print(f"universe: {len(universe)} names; fetching fundamentals (cached)…", file=sys.stderr)
    fundamentals = load_live_fundamentals(
        EODHDClient(),
        universe,
        s.gp_fundamentals_cache_path,
        s.gp_fundamentals_max_age_days,
        today,
        s.fundamentals_reporting_lag_days,
    )
    sectors = load_live_sectors(
        get_market_data_service(),
        universe,
        s.gp_sectors_cache_path,
        s.gp_sectors_max_age_days,
        seed=current_universe_sectors(),
    )
    signals = run_gp_strategy(fundamentals, sectors, capital, s.gp_max_names_per_leg, universe)

    gp_scores: dict[str, float] = {}
    for t in universe:
        gp = gross_profitability(fundamentals.get(t))
        if gp is not None:
            gp_scores[t] = float(gp)

    as_of = None
    try:
        with open(s.live_universe_path) as f:
            as_of = json.load(f).get("as_of")
    except (OSError, ValueError):
        pass

    report = format_basket_report(
        signals, gp_scores, sectors, capital, len(universe), len(gp_scores), as_of
    )
    print(report)

    if args.json:
        traded = {s2["ticker"] for s2 in signals}
        payload = {
            "as_of_universe": as_of,
            "today": today,
            "capital": capital,
            "universe_n": len(universe),
            "ranked_n": len(gp_scores),
            "signals": signals,
            "gp_scores": {t: gp_scores[t] for t in traded if t in gp_scores},
            "sectors": {t: sectors.get(t) for t in traded},
            "dry_run": True,
        }
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(payload, f, indent=1, default=float)
        print(f"\nwrote {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
