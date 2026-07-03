"""scripts/backtest_peadmc_wf.py -- C2 / small-mid-cap PEAD walk-forward (peadmc/params.py,
ledger #11, N=11). Runs ONCE over the registered full 2015-2026 window on the episode-keyed PIT
tier2/3 universe, TOTAL-RETURN pricing, NET of the ADV cost model. Reports the hedged-long
headline verdict, the GROSS-of-cost curve alongside (the gross-to-net gap is the finding), the
participation-cap binding stats, events-per-listed-name-quarter coverage, the reported-only
secondaries, regime gates, the 2x-cost stress, and the DSR at N=11.

Run via the prefetch launcher (total_return):
    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
      venv/bin/python scripts/run_prefetched.py scripts/backtest_peadmc_wf.py \
      --start 2015-01-01 --end 2026-06-30 --json results/peadmc_wf.json
"""

from __future__ import annotations

import argparse
import bisect
import glob
import json
import os
import statistics
import sys
from datetime import date as _date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scipy.stats import kurtosis, skew  # noqa: E402

from analytics import metrics as M  # noqa: E402
from analytics.regime_buckets import analyze  # noqa: E402
from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.eodhd_connector import EODHDClient  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from peadbt.events import build_events, fetch_earnings  # noqa: E402
from peadmc.params import (  # noqa: E402
    ADV_WINDOW_DAYS,
    BEAR_LEGS,
    DSR_GO_THRESHOLD,
    DSR_TRIAL_COUNT_N,
    LOW_N_LEGS,
    MARKET_TICKER,
    MAX_DD_BOUND,
    REGIME_GATE_SPY_BELOW_200MA,
    UNIVERSE_SNAPSHOT_DIR,
    UNIVERSE_TIERS,
    WINDOW_END,
    WINDOW_START,
)
from peadmc.walkforward import PeadMcWalkForward  # noqa: E402
from pituniverse.membership import load_tiers  # noqa: E402
from stats.deflated_sharpe import deflated_sharpe_ratio  # noqa: E402


def _fmt(x, pct=False):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return "n/a"
    return f"{x * 100:+.2f}%" if pct else f"{x:.2f}"


def _combo(p: dict) -> str:
    return f"h{p['hold']}/t{p['threshold']}"


def _tier_resolver(snapshot_dir: str, tiers):
    """(effective_date, {code: tier}) snapshots, sorted; tier_asof(ticker, date) by bisect."""
    tiers = set(tiers)
    entries = []
    for f in glob.glob(os.path.join(snapshot_dir, "*.json")):
        d = json.load(open(f))
        eff = d.get("effective_for_quarter_start")
        if not eff:
            continue
        tmap = {m["code"]: m["tier"] for m in d["members"] if m["tier"] in tiers}
        entries.append((str(eff), tmap))
    entries.sort(key=lambda e: e[0])
    keys = [e[0] for e in entries]

    def tier_asof(ticker: str, date_iso: str):
        i = bisect.bisect_right(keys, str(date_iso)[:10]) - 1
        return entries[i][1].get(ticker) if i >= 0 else None

    return tier_asof, entries


def _coverage(events, entries) -> dict:
    """events-per-listed-name-quarter, per year: n gated events / n listed tier2/3 name-quarters."""
    ev_by_year: dict[str, int] = {}
    for e in events:
        y = str(e.report_date)[:4]
        ev_by_year[y] = ev_by_year.get(y, 0) + 1
    nq_by_year: dict[str, int] = {}
    for eff, tmap in entries:
        y = eff[:4]
        nq_by_year[y] = nq_by_year.get(y, 0) + len(tmap)
    out = {}
    for y in sorted(set(ev_by_year) | set(nq_by_year)):
        nq = nq_by_year.get(y, 0)
        out[y] = {
            "n_events": ev_by_year.get(y, 0),
            "name_quarters": nq,
            "events_per_name_quarter": round(ev_by_year.get(y, 0) / nq, 4) if nq else None,
        }
    return out


def _dsr(net_returns) -> dict:
    r = [float(x) for x in net_returns]
    if len(r) < 20:
        return {"dsr": None, "note": "too few OOS days"}
    sd = statistics.pstdev(r)
    if sd <= 0:
        return {"dsr": None, "note": "degenerate std"}
    sr = statistics.fmean(r) / sd
    sk, ku = float(skew(r, bias=False)), float(kurtosis(r, fisher=False, bias=False))
    ledger = json.load(open("results/test_ledger.json"))
    obs = [
        e["observed_oos_sharpe_annual"] / (M.TRADING_DAYS**0.5)
        for e in ledger.get("entries", [])
        if isinstance(e.get("observed_oos_sharpe_annual"), (int, float))
    ]
    sstd = statistics.pstdev(obs) if len(obs) > 1 else abs(sr) or 1e-6
    return {
        "dsr": deflated_sharpe_ratio(sr, len(r), sk, ku, DSR_TRIAL_COUNT_N, sstd),
        "N": DSR_TRIAL_COUNT_N,
        "sr_per_obs": sr,
        "skew": sk,
        "kurtosis": ku,
        "T": len(r),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    get_settings()
    membership = load_tiers(args.snapshot_dir, UNIVERSE_TIERS)
    tier_asof, entries = _tier_resolver(args.snapshot_dir, UNIVERSE_TIERS)
    candidates = sorted(membership.all_names())
    print(f"PIT tier{UNIVERSE_TIERS} universe: {len(candidates)} names", file=sys.stderr)

    md = wrap_if_enabled(get_market_data_service(), cache_dir=DEFAULT_CACHE_DIR, enabled=True)
    client = EODHDClient()
    rows, fstats = fetch_earnings(client, candidates, WINDOW_START, WINDOW_END, use_cache=True)
    settings = get_settings()
    events_all = build_events(rows, settings.pead_max_abs_surprise, args.start, args.end)
    events = [e for e in events_all if membership.is_member(e.ticker, str(e.report_date)[:10])]
    print(
        f"earnings: {fstats} | events {len(events_all)} -> PIT-gated {len(events)}", file=sys.stderr
    )

    # FROZEN VALIDATION LAYER (875f26b) applied to the EVENT universe: the event engine marks
    # per-event via get_closes_asof, so it bypasses build_panel -- validate each traded name's
    # total-return series against its raw close (the same cross-consistency rule) and EXCLUDE
    # corrupt-price names' events (a total-return adjusted_close underflowing to ~0.001 would
    # otherwise buy ~1e6 shares and blow up the additive $ book). Persisted for the record.
    import numpy as np  # noqa: E402

    from statarb.panel_validation import validate_columns  # noqa: E402

    end_d = _date.fromisoformat(str(args.end)[:10])
    excluded_names: set = set()
    ev_names = sorted({e.ticker for e in events})
    for k, tk in enumerate(ev_names):
        try:
            bars = md.get_bars_asof(tk, end_d, 3200)
        except Exception:
            bars = []
        if len(bars) < 2:
            continue
        adj = np.array([[b.get("adj_close")] for b in bars], dtype=float)
        raw = np.array([[b.get("close")] for b in bars], dtype=float)
        _, excl, _ = validate_columns(adj, [tk], raw)
        if excl:
            excluded_names.add(tk)
        if (k + 1) % 1500 == 0:
            print(
                f"  validation {k + 1}/{len(ev_names)} ({len(excluded_names)} excluded)",
                file=sys.stderr,
            )
    events = [e for e in events if e.ticker not in excluded_names]
    json.dump(sorted(excluded_names), open("results/peadmc_excluded_names.json", "w"), indent=0)
    print(
        f"validation layer: EXCLUDED {len(excluded_names)} corrupt-price names -> events {len(events)}",
        file=sys.stderr,
    )

    # precompute per-event tier + ADV$ (trailing-21d median dollar volume; no look-ahead).
    # RESUMABLE: persisted to a cache keyed "ticker|report_date" so a kill mid-precompute is not
    # lost (this is the largest fetch; do not recompute it from scratch on a resume).
    pcache = "data/peadmc_precompute.json"
    saved: dict = json.load(open(pcache)) if os.path.exists(pcache) else {}
    tier_of: dict = {}
    adv_of: dict = {}
    new = 0
    for n, e in enumerate(events):
        skey = f"{e.ticker}|{e.report_date.isoformat()}"
        key = (e.ticker, e.report_date.isoformat())
        if skey in saved:
            tier_of[key] = saved[skey][0]
            adv_of[key] = saved[skey][1]
            continue
        tier_of[key] = tier_asof(e.ticker, e.report_date.isoformat())
        try:
            bars = md.get_bars_asof(e.ticker, e.report_date, ADV_WINDOW_DAYS + 3)
        except Exception:
            bars = []
        dv = [
            float(b["close"]) * float(b["volume"])
            for b in bars[-ADV_WINDOW_DAYS:]
            if b.get("close") and b.get("volume")
        ]
        adv_of[key] = statistics.median(dv) if dv else None
        saved[skey] = [tier_of[key], adv_of[key]]
        new += 1
        if new % 5000 == 0:
            json.dump(saved, open(pcache, "w"))
            print(
                f"  ADV precompute {n + 1}/{len(events)} ({new} new, checkpointed)", file=sys.stderr
            )
    json.dump(saved, open(pcache, "w"))
    n_adv = sum(1 for v in adv_of.values() if v)
    print(
        f"ADV: {n_adv}/{len(events)} events have trailing-21d dollar volume ({new} newly computed)",
        file=sys.stderr,
    )

    wf = PeadMcWalkForward(md, events, tier_of, adv_of)
    res = wf.run(args.start, args.end)

    s = res.stitched_summary
    g = res.gross_summary

    def spy_asof(d, n):
        return md.get_closes_asof(MARKET_TICKER, d, n)

    regime = (
        analyze(
            res.stitched_dates,
            res.stitched_equity_net,
            spy_asof,
            legs=BEAR_LEGS,
            max_dd=MAX_DD_BOUND,
        )
        if len(res.stitched_dates) >= 2
        else {}
    )
    dsr = _dsr(res.stitched_net_return)
    coverage = _coverage(events, entries)

    gate = regime.get("all_weather_gate", {})
    below = gate.get("spy_below_200ma_net_sharpe")
    all_weather = isinstance(below, (int, float)) and below >= REGIME_GATE_SPY_BELOW_200MA
    bars_go = bool(res.verdict.get("go"))
    dsr_ok = isinstance(dsr.get("dsr"), (int, float)) and dsr["dsr"] >= DSR_GO_THRESHOLD
    final_go = bars_go and dsr_ok and all_weather

    # ---------- report ----------
    print("\n" + "=" * 100)
    print(
        f"PEADMC (C2) WALK-FORWARD -- train {res.train_days}/embargo {res.embargo_days}/test "
        f"{res.test_days}/step {res.step_days} | TOTAL-RETURN | PIT tier{UNIVERSE_TIERS} | HEDGED-LONG headline, NET of ADV costs"
    )
    print("=" * 100)
    print(
        f"{'fold':>4} {'OOS window':>25} {'best':>10} {'IS':>7} {'longS':>7} {'nL':>5} {'nS':>5} {'%cap':>6}"
    )
    print("-" * 100)
    for fr in res.folds:
        f = fr.fold
        o = fr.oos
        print(
            f"{f['index']:>4} {f['oos_start'] + '->' + f['oos_end']:>25} {_combo(fr.best_params):>10} "
            f"{_fmt(fr.is_metric):>7} {_fmt(o.get('long_net_sharpe')):>7} {str(o.get('n_long')):>5} "
            f"{str(o.get('n_short')):>5} {_fmt(o.get('pct_capped')):>6}"
        )
    for sk in res.skipped:
        print(f"  - SKIPPED: {sk.get('reason', sk)}")
    print(
        f"STITCHED OOS (HEDGED-LONG, NET): Sharpe {_fmt(s.get('net_sharpe'))} | net {_fmt(s.get('net_return'), pct=True)} "
        f"| PF {_fmt(s.get('profit_factor'))} | maxDD {_fmt(s.get('max_drawdown'), pct=True)} "
        f"| %pos {_fmt(s.get('pct_positive_windows'))} | aligned beta {_fmt(s.get('aligned_beta'))}"
    )
    print(
        f"GROSS-of-cost alongside: Sharpe {_fmt(g.get('gross_sharpe'))} | gross {_fmt(g.get('gross_return'), pct=True)} "
        f"|| GROSS-TO-NET GAP: return {_fmt(g.get('gross_to_net_return_gap'), pct=True)}, "
        f"Sharpe {_fmt(g.get('gross_to_net_sharpe_gap'))}  <-- the finding"
    )
    p = res.participation
    print(
        f"Participation cap ({_fmt(p.get('cap') * 100 if p.get('cap') else None)}% ADV): "
        f"{p.get('n_capped')}/{p.get('n_opened')} fills capped ({_fmt(p.get('pct_capped'))}%), "
        f"avg participation {_fmt(p.get('avg_participation'))}, max {_fmt(p.get('max_participation'))}, "
        f"skipped-no-ADV {p.get('n_skipped_no_adv')}"
    )
    print(
        f"2x-cost stress (spread x2, impact k x2): net Sharpe {_fmt((res.stress.get('cost_2x') or {}).get('net_sharpe'))} "
        f"net {_fmt((res.stress.get('cost_2x') or {}).get('net_return'), pct=True)}"
    )
    dn = res.secondaries.get("dollar_neutral", {})
    sh = res.secondaries.get("short_hedged", {})
    print(
        f"Secondaries (REPORTED, never headline): dollar-neutral Sharpe {_fmt(dn.get('net_sharpe'))} beta {_fmt(dn.get('aligned_beta'))} "
        f"| short-hedged Sharpe {_fmt(sh.get('net_sharpe'))} beta {_fmt(sh.get('aligned_beta'))} [borrow UNMODELLED]"
    )
    print(f"Param stability: {res.param_stability}")
    print(
        f"Regime gate (SPY<200dMA net Sharpe): {_fmt(below)} (n={gate.get('spy_below_200ma_n_days')}) "
        f"-> {'all-weather (>=0)' if all_weather else 'NOT all-weather (<0)'}"
    )
    for name in BEAR_LEGS:
        b = (regime.get("calendar_legs") or {}).get(name)
        lown = " [LOW-N, never sole basis]" if name in LOW_N_LEGS else ""
        print(
            f"  leg {name}: net Sharpe {_fmt(b.get('net_sharpe')) if b else 'n/a'} n={b.get('n_days') if b else 0}{lown}"
        )
    print("Coverage (events per listed name-quarter, per year):")
    for y, c in coverage.items():
        print(
            f"  {y}: {c['n_events']:>6} events / {c['name_quarters']:>6} name-quarters = {c['events_per_name_quarter']}"
        )
    print(
        f"DSR (Bailey-Lopez de Prado, N={DSR_TRIAL_COUNT_N}): {_fmt(dsr.get('dsr'))} (need >= {DSR_GO_THRESHOLD}) "
        f"| sr/obs {_fmt(dsr.get('sr_per_obs'))} skew {_fmt(dsr.get('skew'))} kurt {_fmt(dsr.get('kurtosis'))} T {dsr.get('T')}"
    )
    print("-" * 100)
    for c in res.verdict.get("checks", []):
        print(
            f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}: {c['actual']} (need {c['direction']} {c['threshold']})"
        )
    print(
        f"GATES: bars {'PASS' if bars_go else 'FAIL'} | DSR {'PASS' if dsr_ok else 'FAIL'} | all-weather {'PASS' if all_weather else 'FAIL'}"
    )
    print(f"PRE-REGISTERED VERDICT: {'GO' if final_go else 'NO-GO'}")
    print("=" * 100)

    if args.json:
        payload = res.to_dict()
        payload.update(
            {
                "regime": regime,
                "dsr": dsr,
                "coverage": coverage,
                "gates": {"bars_go": bars_go, "dsr_ok": dsr_ok, "all_weather": all_weather},
                "final_verdict": "GO" if final_go else "NO-GO",
                "n_universe": len(candidates),
                "n_events_gated": len(events),
                "window": [args.start, args.end],
                "pricing": os.getenv("BACKTEST_PRICE_ADJUSTMENT", "?"),
            }
        )
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as fh:
            json.dump(payload, fh, indent=1, default=float)
        print(f"Wrote {args.json}", file=sys.stderr)


if __name__ == "__main__":
    main()
