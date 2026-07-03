"""scripts/backtest_pead_short_borrow.py — OFFLINE borrow/capacity STRESS of the
market-neutral short-side PEAD book (docs/research/edge-research-log.md §4). Primary construction
= short-only + SPY hedge, hold 40. 455 names, 2022-2026, notional 0.01.

The §4 edge (net Sharpe 1.32 at 50 bps borrow) assumed a FLAT, optimistic borrow. The
biggest negative surprises are exactly the hard-to-borrow names. This stresses that.

NO FABRICATION: no real borrow feed exists here — every borrow bps is a DISCLOSED stress
assumption / sensitivity, never real data. No volume feed → real dollar-ADV (capacity,
diagnostic 4) is UNAVAILABLE and reported as such. The borrow-difficulty proxy is
|EPS surprise| magnitude (STYLIZED: bigger negative surprise → assumed harder to borrow).

Five diagnostics (pre-registered bars unchanged: net Sharpe > 0.3 | PF > 1.05 | %pos > 60
| maxDD ≤ 25%; the market-neutral row is the headline):
  1. flat-haircut sweep 0..750 bps + breakeven bps
  2. difficulty-tiered haircut (stylized schedule, disclosed)
  3. HTB exclusion — drop the top-|surprise| quartile as un-shortable; edge on the
     borrowable subset + what fraction of alpha came from the excluded tranche
  4. capacity — UNAVAILABLE (no ADV feed)
  5. extreme vs moderate |surprise| bucket decomposition at each haircut level

    python scripts/backtest_pead_short_borrow.py --start 2022-01-01 --end 2026-06-30 \
        --universe-file data/statarb_universe.txt --json pead_wf_short_borrow.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.borrow_stress import (  # noqa: E402
    EXTREME_PCTILE,
    SWEEP_BPS,
    TIER_BPS,
    TIER_PCTILES,
    flat_sweep,
    make_tiered_rate_fn,
    market_neutral_short,
    percentile,
)
from peadbt.events import DEFAULT_CACHE_DIR as EARNINGS_CACHE_DIR  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadbt.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402
from peadbt.walkforward import PEADWalkForward  # noqa: E402


def _num(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _pct(x):
    return f"{x * 100:+.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _dd(x):
    return (
        f"-{abs(x) * 100:.2f}%"
        if isinstance(x, (int, float)) and not isinstance(x, bool)
        else "n/a"
    )


def _rate(x):
    return f"{x * 100:.1f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _bps(x):
    return f"{x:.0f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "never"


def _sweep_rows(title, sweep):
    print(f"  {title}")
    print(
        f"    {'bps':>5} {'Sharpe':>7} {'PF':>5} {'maxDD':>8} {'%pos':>6} {'ret':>9} {'verdict':>7}"
    )
    for r in sweep["levels"]:
        print(
            f"    {r['bps']:>5.0f} {_num(r['net_sharpe']):>7} {_num(r['profit_factor']):>5} "
            f"{_dd(r['max_drawdown']):>8} {_rate((r['pct_positive_windows'] or 0)/100):>6} "
            f"{_pct(r['net_return']):>9} {'GO' if r['go'] else 'NO-GO':>7}"
        )
    be = sweep["breakeven"]
    print(
        f"    breakeven: net Sharpe→0.3 at {_bps(be['net_sharpe_0.3'])} bps | "
        f"PF→1.05 at {_bps(be['profit_factor_1.05'])} bps | "
        f"FIRST BAR FAILS at {_bps(be['first_bar_fails_bps'])} bps"
    )


def print_report(store: dict) -> None:
    c = store["config"]
    print("\n" + "=" * 100)
    print("PEAD SHORT-SIDE BORROW/CAPACITY STRESS — where does the market-neutral edge break?")
    print("=" * 100)
    print("PRE-REGISTERED bars (unchanged): net Sharpe > 0.3 | PF > 1.05 | %pos > 60 | maxDD ≤ 25%")
    print(
        f"Construction: short-only + SPY hedge, hold {c['hold']} | {c['n_short_events']} negative-surprise events"
    )
    print(
        "DISCLOSURE: all borrow bps are STRESS ASSUMPTIONS, not real borrow data. Difficulty "
        "proxy = |EPS surprise| (stylized). No ADV feed → capacity unavailable."
    )

    print("-" * 100)
    print("[1] FLAT-HAIRCUT SWEEP (the headline sensitivity):")
    _sweep_rows("all negative-surprise shorts:", store["diag1_flat_sweep"])

    print("-" * 100)
    t = store["diag2_tiered"]
    print("[2] DIFFICULTY-TIERED HAIRCUT (stylized, disclosed):")
    print(
        f"    schedule by |surprise| pctile {list(TIER_PCTILES)} → bps {list(TIER_BPS)} "
        f"(thresholds: {[round(x,4) for x in t['thresholds']]})"
    )
    s = t["summary"]
    print(
        f"    tiered → Sharpe {_num(s['net_sharpe'])} | PF {_num(s['profit_factor'])} | "
        f"maxDD {_dd(s['max_drawdown'])} | %pos {_rate((s['pct_positive_windows'] or 0)/100)} | "
        f"ret {_pct(s['net_return'])} → {'GO' if t['go'] else 'NO-GO'}"
    )

    print("-" * 100)
    h = store["diag3_htb"]
    print(
        f"[3] HTB EXCLUSION — drop top |surprise| quartile (≥ p{EXTREME_PCTILE:.0f}) as un-shortable:"
    )
    for name in ("full", "borrowable_moderate", "excluded_extreme"):
        b = h[name]
        print(
            f"    {name:<20} n={b['n_trades']:>5} | Sharpe {_num(b['net_sharpe']):>6} | "
            f"PF {_num(b['profit_factor']):>5} | ret {_pct(b['net_return']):>9} | "
            f"{'GO' if b['go'] else 'NO-GO'}  (@ {h['at_bps']:.0f} bps)"
        )
    print(
        f"    → borrowable-only survives: {h['borrowable_survives']} | "
        f"~{_rate(h['alpha_fraction_from_extreme'])} of the $ alpha came from the EXCLUDED tranche"
    )

    print("-" * 100)
    print(
        "[4] CAPACITY: UNAVAILABLE (no volume/ADV feed in the connectors → cannot cap by % of ADV; "
        "not fabricated)."
    )

    print("-" * 100)
    print(
        "[5] EXTREME vs MODERATE |surprise| BUCKETS (pre-declared split at "
        f"p{EXTREME_PCTILE:.0f}, |surprise| ≥ {store['diag5']['extreme_threshold']:.4f}):"
    )
    _sweep_rows(
        f"EXTREME (top quartile, n≈{store['diag5']['extreme_n']}) — HTB/expensive:",
        store["diag5"]["extreme_sweep"],
    )
    _sweep_rows(
        f"MODERATE (bottom 75%, n≈{store['diag5']['moderate_n']}) — borrowable/cheaper:",
        store["diag5"]["moderate_sweep"],
    )

    print("-" * 100)
    print("HONEST READ:")
    for line in store["read"]:
        print(f"  · {line}")
    print("=" * 100)


def _run_wf(events, settings, cost, md, hold, notional, tickers, uni, max_dd, start, end):
    wf = PEADWalkForward(
        events=events,
        settings=settings,
        cost_model=cost,
        market_data=md,
        benchmark="SPY",
        grid=[{"hold_days": hold, "surprise_threshold": 0.0}],
        notional_pct=notional,
        universe_source=uni,
        universe_size=len(tickers),
    )
    res = wf.run(start, end, train_days=252, test_days=126, step_days=126, max_dd=max_dd)
    return wf, res


def main() -> None:
    ap = argparse.ArgumentParser(description="OFFLINE PEAD short-side borrow/capacity stress.")
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--notional-pct", type=float, default=0.01)
    ap.add_argument("--hold-days", type=int, default=40)
    ap.add_argument("--max-dd", type=float, default=0.25)
    ap.add_argument(
        "--base-bps", type=float, default=50.0, help="reference bps for the HTB split (diag 3)"
    )
    ap.add_argument("--json", default=None)
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    ap.add_argument("--earnings-cache-dir", default=EARNINGS_CACHE_DIR)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    tickers = load_universe(args.universe_file)
    uni = os.path.basename(args.universe_file)
    max_abs = settings.pead_max_abs_surprise
    capital = float(settings.backtest_initial_capital)

    client = EODHDClient()
    if not client.api_key:
        print("EODHD_API_KEY not set — cannot fetch earnings. Nothing fabricated.")
        return
    print(f"Fetching earnings: {len(tickers)} tickers, {args.start}→{args.end}…")
    rows_by_ticker, _ = fetch_earnings(
        client,
        tickers,
        args.start,
        args.end,
        cache_dir=args.earnings_cache_dir,
        use_cache=not args.no_cache,
    )
    events = build_events(rows_by_ticker, max_abs, args.start, args.end)
    shorts = [e for e in events if e.surprise < 0.0]  # negative-surprise = short side
    if not shorts:
        print("No negative-surprise events — nothing to stress.")
        return

    # PRE-DECLARED split (before any performance is seen): |surprise| top quartile = extreme/HTB.
    abs_surp = [abs(e.surprise) for e in shorts]
    extreme_thr = percentile(abs_surp, EXTREME_PCTILE)
    extreme_ev = [e for e in shorts if abs(e.surprise) >= extreme_thr]
    moderate_ev = [e for e in shorts if abs(e.surprise) < extreme_thr]
    print(
        f"Short events: {len(shorts)} | extreme (|surp|≥{extreme_thr:.4f}) {len(extreme_ev)} | "
        f"moderate {len(moderate_ev)}"
    )

    md = wrap_if_enabled(
        get_market_data_service(), cache_dir=args.cache_dir, enabled=not args.no_cache
    )

    print("Walk-forward (all shorts)…")
    wf_all, res_all = _run_wf(
        shorts,
        settings,
        cost,
        md,
        args.hold_days,
        args.notional_pct,
        tickers,
        uni,
        args.max_dd,
        args.start,
        args.end,
    )
    print("Walk-forward (moderate / borrowable)…")
    wf_mod, res_mod = _run_wf(
        moderate_ev,
        settings,
        cost,
        md,
        args.hold_days,
        args.notional_pct,
        tickers,
        uni,
        args.max_dd,
        args.start,
        args.end,
    )
    print("Walk-forward (extreme / HTB)…")
    wf_ext, res_ext = _run_wf(
        extreme_ev,
        settings,
        cost,
        md,
        args.hold_days,
        args.notional_pct,
        tickers,
        uni,
        args.max_dd,
        args.start,
        args.end,
    )

    def mn(wf, res, rate_fn):
        return market_neutral_short(
            res, wf._spy_close, wf._spy_returns, capital, rate_fn, args.max_dd
        )

    # ── diagnostics ──────────────────────────────────────────────────────────
    diag1 = flat_sweep(res_all, wf_all._spy_close, wf_all._spy_returns, capital, args.max_dd)

    tier_fn = make_tiered_rate_fn(abs_surp)
    t_sum, t_verd, t_n, _ = mn(wf_all, res_all, tier_fn)
    diag2 = {
        "thresholds": [percentile(abs_surp, p) for p in TIER_PCTILES],
        "summary": t_sum,
        "go": t_verd["go"],
        "n_trades": t_n,
    }

    from peadbt.borrow_stress import flat_rate

    base = flat_rate(args.base_bps)
    full_s, full_v, full_n, _ = mn(wf_all, res_all, base)
    mod_s, mod_v, mod_n, _ = mn(wf_mod, res_mod, base)
    ext_s, ext_v, ext_n, _ = mn(wf_ext, res_ext, base)
    full_pnl = (full_s.get("net_return") or 0.0) * capital
    ext_pnl = (ext_s.get("net_return") or 0.0) * capital
    alpha_frac = (ext_pnl / full_pnl) if full_pnl else None
    diag3 = {
        "at_bps": args.base_bps,
        "full": {
            "n_trades": full_n,
            "go": full_v["go"],
            **{k: full_s.get(k) for k in ("net_sharpe", "profit_factor", "net_return")},
        },
        "borrowable_moderate": {
            "n_trades": mod_n,
            "go": mod_v["go"],
            **{k: mod_s.get(k) for k in ("net_sharpe", "profit_factor", "net_return")},
        },
        "excluded_extreme": {
            "n_trades": ext_n,
            "go": ext_v["go"],
            **{k: ext_s.get(k) for k in ("net_sharpe", "profit_factor", "net_return")},
        },
        "borrowable_survives": bool(mod_v["go"]),
        "alpha_fraction_from_extreme": alpha_frac,
    }

    diag5 = {
        "extreme_threshold": extreme_thr,
        "extreme_n": len(extreme_ev),
        "moderate_n": len(moderate_ev),
        "extreme_sweep": flat_sweep(
            res_ext, wf_ext._spy_close, wf_ext._spy_returns, capital, args.max_dd
        ),
        "moderate_sweep": flat_sweep(
            res_mod, wf_mod._spy_close, wf_mod._spy_returns, capital, args.max_dd
        ),
    }

    # honest read
    be = diag1["breakeven"]["net_sharpe_0.3"]
    mod_go = diag3["borrowable_survives"]
    read = [
        f"Flat-haircut breakeven: net Sharpe hits 0.3 at ~{_bps(be)} bps; the first pre-registered "
        f"bar fails at ~{_bps(diag1['breakeven']['first_bar_fails_bps'])} bps.",
        (
            f"The BORROWABLE (moderate) subset {'SURVIVES' if mod_go else 'FAILS'} the bars on its own "
            f"— {'the edge is NOT purely in the hard-to-borrow names' if mod_go else 'the edge leans on the excluded tranche'}."
        ),
        (
            f"~{_rate(alpha_frac)} of the dollar alpha (at {args.base_bps:.0f} bps) came from the EXTREME "
            f"(top-quartile |surprise|, hard-to-borrow) tranche."
        ),
        "Capacity is unmeasured (no ADV feed): even if the edge survives borrow, deployable AUM is unknown.",
        "Single bull regime; borrow rates are stylized assumptions, not a feed — treat breakevens as "
        "sensitivity, not a guarantee.",
    ]

    store = {
        "config": {
            "start": args.start,
            "end": args.end,
            "hold": args.hold_days,
            "notional_pct": args.notional_pct,
            "n_short_events": len(shorts),
            "extreme_pctile": EXTREME_PCTILE,
            "sweep_bps": list(SWEEP_BPS),
            "difficulty_proxy": "abs(EPS surprise) — STYLIZED, not real borrow data",
            "adv_capacity": "unavailable (no volume/ADV feed)",
        },
        "diag1_flat_sweep": diag1,
        "diag2_tiered": diag2,
        "diag3_htb": diag3,
        "diag4_capacity": "unavailable (no ADV feed)",
        "diag5": diag5,
        "read": read,
    }
    print_report(store)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(store, f, indent=2)
        print(f"Wrote JSON {args.json}")
    if not args.no_cache and hasattr(md, "stats"):
        st = md.stats()
        print(f"Price cache: {st['hits']} hits, {st['misses']} misses, {st['files']} files")


if __name__ == "__main__":
    main()
