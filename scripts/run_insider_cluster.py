"""scripts/run_insider_cluster.py -- EXPLORATORY, OFF-LEDGER insider cluster-buy event study.

Reads the CACHED SEC EDGAR quarterly ZIPs the preflight populated (no re-download), builds
cluster-buy events, and runs a hedged LONG event book under peadmc's realistic ADV cost model.
Every readout is PRE-DECLARED in insiderbt/design.py and frozen before this run; the DECAY GATE
(net Sharpe >= 0.3 in BOTH halves) is the primary readout, because insider buying is heavily
published and this program has already watched the profitability cross-section decay post-2020.

OFF-LEDGER: results/test_ledger.json is untouched (N=12), no DSR is computed, and the verdict
language is DESCRIPTIVE. Nothing here claims a GO.

    python scripts/run_insider_cluster.py
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
from datetime import date as _date
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics import metrics as M  # noqa: E402
from insiderbt import car as CAR  # noqa: E402
from insiderbt.barstore import BarStore  # noqa: E402
from insiderbt.design import (  # noqa: E402
    ADV_PARTICIPATION_CAP,
    ADV_WINDOW_DAYS,
    BEAR_2022,
    BETA_REPORT_ABS,
    CAPITAL,
    CAR_DIAGNOSTIC_HOLDS,
    CAR_HEADLINE_HOLD,
    CLUSTER_MIN_OWNERS,
    CLUSTER_WINDOW_DAYS,
    COST_STRESS_MULT,
    DECAY_FLOOR_NET_SHARPE,
    DECAY_SPLIT_A_END,
    DECAY_SPLIT_B_START,
    EDGAR_CACHE_DIR,
    ENTRY_PRICE_RULE,
    EVENT_DATE_RULE,
    EXIT_PRICE_RULE,
    HALF_SPREAD_BPS,
    HOLD_DAYS,
    IMPACT_K_BPS,
    MARKET_TICKER,
    MAX_GROSS_EXPOSURE,
    NOTIONAL_PCT,
    PRICE_ADJUSTMENT,
    PRICE_CACHE_DIR,
    REALIZED_VS_MODELLED_MULT_OBSERVED,
    UNIVERSE_SNAPSHOT_DIR,
    UNIVERSE_TIERS,
    WINDOW_END,
    WINDOW_START,
)
from insiderbt.events import MissingQuarter, build_events  # noqa: E402
from insiderbt.walkforward import InsiderWalkForward  # noqa: E402
from peadmc.costs import ADVCostModel  # noqa: E402  (frozen package, read-only)
from pituniverse.membership import load_tiers  # noqa: E402
from surprise.pricecache import (  # noqa: E402  (reused wrapper; OWN cache dir, surprise's untouched)
    QuotaExhausted,
    build_durable_price_provider,
)

OUT_PATH = "results/insider_cluster_exploratory_2015plus.json"
REPRODUCE = "python scripts/run_insider_cluster.py"


def _git_commit():
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        return (r.stdout.strip() or None) if r.returncode == 0 else None
    except Exception:
        return None


def _write(out: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    os.replace(tmp, path)


def _tier_resolver(snapshot_dir: str, tiers):
    """(effective_date, {code: tier}) snapshots sorted; tier_asof(ticker, date). Same as peadmc."""
    import bisect as _b
    tiers = set(tiers)
    entries = []
    for f in glob.glob(os.path.join(snapshot_dir, "*.json")):
        with open(f) as fh:
            d = json.load(fh)
        eff = d.get("effective_for_quarter_start")
        if not eff:
            continue
        entries.append((str(eff), {m["code"]: m["tier"] for m in d["members"]
                                   if m["tier"] in tiers}))
    entries.sort(key=lambda e: e[0])
    keys = [e[0] for e in entries]

    def tier_asof(ticker, date_iso):
        i = _b.bisect_right(keys, str(date_iso)[:10]) - 1
        return entries[i][1].get(ticker) if i >= 0 else None

    return tier_asof


def _delisted_ever(snapshot_dir: str, tiers) -> dict:
    out: dict = {}
    for f in glob.glob(os.path.join(snapshot_dir, "*.json")):
        with open(f) as fh:
            d = json.load(fh)
        for m in d.get("members", []):
            if m.get("tier") in tiers and m.get("delisted"):
                out[m["code"]] = True
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=WINDOW_START)
    ap.add_argument("--end", default=WINDOW_END)
    ap.add_argument("--out", default=OUT_PATH)
    args = ap.parse_args()

    out: dict = {
        "exploratory": True,
        "registered": False,
        "study": ("EXPLORATORY insider cluster-buy event study -- hedged LONG event book on SEC "
                  "Form-4 open-market cluster buys over the PIT tier1+2 universe, net of "
                  "peadmc's realistic ADV cost model."),
        "ledger_note": ("OFF-LEDGER: results/test_ledger.json untouched (N=12); no DSR gate; no "
                        "GO/NO-GO claimed. insiderbt/design.py is a frozen DESIGN record, "
                        "deliberately not named params.py -- it buys no registration credit."),
        "run_at": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "edgar_cache_dir": EDGAR_CACHE_DIR,
            "edgar_cache_note": ("the task brief referred to data_cache/edgar_form345/, which does "
                                 "not exist; the preflight (392ee01) cached here, under data/. "
                                 "No re-download was performed."),
            "preflight": "results/insider_coverage_preflight.json (commit 392ee01)",
            "universe": {"snapshot_dir": UNIVERSE_SNAPSHOT_DIR, "tiers": list(UNIVERSE_TIERS)},
            "window": [args.start, args.end],
        },
        "frozen_design": {
            "signal": {"cluster_min_distinct_owners": CLUSTER_MIN_OWNERS,
                       "cluster_window_days": CLUSTER_WINDOW_DAYS,
                       "owner_identity": "RPTOWNERCIK",
                       "non_overlapping_per_issuer": True,
                       "form_scope": "DOCUMENT_TYPE '4' only; 4/A amendments excluded",
                       "transaction_code": "P (open-market purchase), non-derivative only",
                       "event_date_rule": EVENT_DATE_RULE},
            "book": {"side": "long_only_hedged", "hedge": "beta-1 SPY short on net exposure",
                     "hold_days": HOLD_DAYS, "capital": CAPITAL, "notional_pct": NOTIONAL_PCT,
                     "max_gross_exposure": MAX_GROSS_EXPOSURE,
                     "entry_price_rule": ENTRY_PRICE_RULE, "exit_price_rule": EXIT_PRICE_RULE},
            "pricing": {"adjustment": PRICE_ADJUSTMENT,
                        "matches": "peadmc.params.PRICE_ADJUSTMENT_PRIMARY",
                        "provider": "EODHD", "cache_dir": PRICE_CACHE_DIR},
            "costs": {"model": "peadmc.costs.ADVCostModel (read-only import)",
                      "adv_window_days": ADV_WINDOW_DAYS,
                      "participation_cap": ADV_PARTICIPATION_CAP,
                      "half_spread_bps_by_tier": HALF_SPREAD_BPS, "impact_k_bps": IMPACT_K_BPS,
                      "stress_mult": COST_STRESS_MULT},
            "decay_gate": {"split_a_end": DECAY_SPLIT_A_END, "split_b_start": DECAY_SPLIT_B_START,
                           "floor_net_sharpe_both_halves": DECAY_FLOOR_NET_SHARPE,
                           "note": "'>0' explicitly does not count; the floor is 0.3 in BOTH"},
            "car": {"headline_hold": CAR_HEADLINE_HOLD,
                    "diagnostic_holds": list(CAR_DIAGNOSTIC_HOLDS),
                    "anchoring": "stock and SPY both anchored at the entry-day adjusted OPEN"},
        },
        "reproduce": REPRODUCE,
        "git_commit": _git_commit(),
    }
    _write(out, args.out)

    # -- universe + events -----------------------------------------------------
    membership = load_tiers(UNIVERSE_SNAPSHOT_DIR, set(UNIVERSE_TIERS), survivors_only=False)
    delisted_ever = _delisted_ever(UNIVERSE_SNAPSHOT_DIR, set(UNIVERSE_TIERS))
    tier_asof = _tier_resolver(UNIVERSE_SNAPSHOT_DIR, UNIVERSE_TIERS)
    print("building cluster events from the cached EDGAR ZIPs ...", file=sys.stderr)
    try:
        events, ev_stats = build_events(membership, delisted_ever, EDGAR_CACHE_DIR,
                                        args.start, args.end)
    except MissingQuarter as e:
        out["stopped"] = f"EDGAR cache incomplete: {e}"
        _write(out, args.out)
        print("STOPPED: " + out["stopped"], file=sys.stderr)
        return 3
    out["events"] = {"build_stats": ev_stats}
    _write(out, args.out)
    print(f"events: {len(events)} (from {ev_stats['clusters_found']} clusters)", file=sys.stderr)
    if not events:
        out["stopped"] = "no events survived the PIT gate; nothing to run"
        _write(out, args.out)
        return 3

    # -- prices ---------------------------------------------------------------
    # ONE full-history fetch per name via BarStore; every as-of / on-date / ADV query is then
    # served from memory. Marking positions daily through the per-date disk cache would otherwise
    # cost ~1e6 upstream calls for a 60-day hold over this many events.
    md, disk_cache = build_durable_price_provider(adjustment=PRICE_ADJUSTMENT,
                                                  cache_dir=PRICE_CACHE_DIR)
    end_d = _date.fromisoformat(str(args.end)[:10])
    store = BarStore(md, end_d)

    # -- validation layer (peadmc's FROZEN guard, applied to this event universe) ------------
    # A total-return adjusted_close that underflows to ~0.001 would buy ~1e6 shares and blow up
    # the additive $ book. peadmc excludes such names; we apply the identical rule -- off the SAME
    # loaded series, so it costs no extra call.
    from statarb.panel_validation import validate_columns  # noqa: E402

    ev_names = sorted({e.ticker for e in events})
    excluded: set = set()
    no_history: set = set()
    for k, tk in enumerate(ev_names):
        try:
            bars = store.raw_bars(tk)
        except QuotaExhausted:
            out["stopped"] = ("EODHD quota exhausted while loading price history; rerun after the "
                             "quota resets -- the disk cache is durable so this resumes.")
            _write(out, args.out)
            print("STOPPED: " + out["stopped"], file=sys.stderr)
            return 4
        except Exception:
            bars = []
        if len(bars) < 2:
            no_history.add(tk)
            continue
        adj = np.array([[b.get("adj_close")] for b in bars], dtype=float)
        raw = np.array([[b.get("close")] for b in bars], dtype=float)
        _, excl, _ = validate_columns(adj, [tk], raw)
        if excl:
            excluded.add(tk)
        if (k + 1) % 500 == 0:
            print(f"  history+validation {k + 1}/{len(ev_names)} "
                  f"({len(excluded)} excluded, {len(no_history)} no-history)", file=sys.stderr)
    store.load(MARKET_TICKER)
    events = [e for e in events if e.ticker not in excluded]
    out["events"]["validation_layer"] = {
        "rule": "statarb.panel_validation.validate_columns (peadmc's frozen guard)",
        "n_names_checked": len(ev_names), "n_names_excluded": len(excluded),
        "excluded_sample": sorted(excluded)[:25],
        "n_names_without_history": len(no_history),
        "no_history_note": ("names the price provider serves no history for; their events cannot "
                           "be priced and are dropped by the engine as no_entry_open_price, "
                           "counted there -- never given a synthetic price"),
        "n_events_after": len(events),
    }
    out["prices"] = {"barstore": store.stats(), "disk_cache": disk_cache.stats()}
    _write(out, args.out)
    print(f"validation: excluded {len(excluded)} names -> {len(events)} events", file=sys.stderr)

    # -- per-event tier + ADV$ (from the in-memory store; no extra calls) -----
    tier_of: dict = {}
    adv_of: dict = {}
    for e in events:
        key = (e.ticker, e.event_date_iso)
        tier_of[key] = tier_asof(e.ticker, e.event_date_iso)
        adv_of[key] = store.adv_dollars_asof(e.ticker, e.event_date, ADV_WINDOW_DAYS)
    n_adv = sum(1 for v in adv_of.values() if v)
    out["events"]["adv_coverage"] = {
        "n_events": len(events), "n_with_adv": n_adv,
        "adv_rule": "trailing 21-bar median close*volume as of the event date (peadmc's rule)",
        "no_adv_note": "an event with no usable ADV$ is SKIPPED by the engine, never given a guess",
    }
    _write(out, args.out)
    print(f"ADV: {n_adv}/{len(events)} events priced", file=sys.stderr)

    # -- books ----------------------------------------------------------------
    wf = InsiderWalkForward(store, tier_of, adv_of, capital=CAPITAL, notional_pct=NOTIONAL_PCT,
                            hold_days=HOLD_DAYS, max_gross_exposure=MAX_GROSS_EXPOSURE,
                            benchmark=MARKET_TICKER)
    base_cost = ADVCostModel(half_spread_bps=HALF_SPREAD_BPS, impact_k_bps=IMPACT_K_BPS,
                             participation_cap=ADV_PARTICIPATION_CAP)
    stress_cost = ADVCostModel(half_spread_bps=HALF_SPREAD_BPS, impact_k_bps=IMPACT_K_BPS,
                               participation_cap=ADV_PARTICIPATION_CAP,
                               spread_mult=COST_STRESS_MULT, impact_mult=COST_STRESS_MULT)

    print("running full-sample book ...", file=sys.stderr)
    full = wf.run_book(events, args.start, args.end, base_cost)
    dates_all = full.dates

    import bisect as _bis

    def entry_index_of(ev):
        i = _bis.bisect_right([_date.fromisoformat(d) for d in dates_all], ev.event_date) \
            if False else _bis.bisect_right(dates_all, ev.event_date_iso)
        return i if i < len(dates_all) - 1 else None

    entry_date_of = {}
    for ev in events:
        i = entry_index_of(ev)
        entry_date_of[(ev.ticker, ev.event_date_iso)] = dates_all[i] if i is not None else None

    out["full_sample"] = {
        "hedged_net": wf.summarize(full.dates, full.equity_hedged_net,
                                   round_trips=full.round_trips),
        "hedged_gross": wf.summarize(full.dates, full.equity_hedged_gross),
        "unhedged_net": wf.summarize(full.dates, full.equity_net),
        "engine": full.raw_summary,
        "beta_report_bound": BETA_REPORT_ABS,
    }
    _write(out, args.out)

    # -- walk-forward stitched OOS -------------------------------------------
    print("running walk-forward folds ...", file=sys.stderr)
    st = wf.stitched_oos(events, args.start, args.end, base_cost)
    out["walk_forward"] = {
        "geometry": st["geometry"], "n_folds": st["n_folds"],
        "folds_skipped": st["folds_skipped"],
        "n_events_in_oos": st["n_events_in_oos"],
        "n_events_outside_any_oos": st["n_events_outside_any_oos"],
        "outside_note": ("events entering in the first train block or an embargo gap belong to no "
                        "OOS block and are excluded from the stitched curve -- counted here"),
        "is_selects_nothing": True,
        "stitched_net": wf.summarize(st["dates"], st["equity_net"]) if st["dates"] else {},
        "per_fold": st["per_fold"],
    }
    _write(out, args.out)

    # -- decay gate (PRIMARY) -------------------------------------------------
    print("running decay-gate halves ...", file=sys.stderr)

    def _half(pred):
        """Metrics on the half's ACTIVE window only.

        A half-sample book run over the whole 2015-2026 range sits flat for the other half. Those
        flat days are not neutral: adding zero-return rows scales the mean by the active fraction k
        but the standard deviation by only sqrt(k), so the Sharpe is deflated by ~sqrt(k) (about
        0.71 at k=0.5). Comparing a deflated A against a deflated B would understate BOTH halves
        and make the pre-declared 0.3 floor harsher than declared. The curve is therefore sliced to
        [first entry, last exit] before summarizing; the undiluted full-range figure is reported
        alongside so the difference is auditable rather than hidden.
        """
        sub = [ev for ev in events
               if (ed := entry_date_of.get((ev.ticker, ev.event_date_iso))) and pred(ed)]
        if not sub:
            return {"n_events": 0, "net_sharpe": None, "note": "no events in half"}, None
        br = wf.run_book(sub, args.start, args.end, base_cost)
        trips = br.round_trips
        if trips:
            lo = min(str(t["entry_date"])[:10] for t in trips)
            hi = max(str(t["exit_date"])[:10] for t in trips)
            s = wf.window_slice_summary(br.dates, br.equity_hedged_net, lo, hi)
            s["profit_factor_trades"] = M.profit_factor(trips)
            s["active_window"] = [lo, hi]
        else:
            s = {"net_sharpe": None, "note": "no round trips"}
        s["n_events"] = len(sub)
        s["n_round_trips"] = len(trips)
        s["full_range_diluted"] = {
            "note": ("same book measured across the whole window incl. inactive months; Sharpe is "
                     "deflated by ~sqrt(active fraction) and is NOT the gate figure"),
            **{k: v for k, v in wf.summarize(br.dates, br.equity_hedged_net).items()
               if k in ("net_sharpe", "pct_positive_months", "n_days")},
        }
        return s, br

    a_stats, _ = _half(lambda d: str(d)[:10] <= DECAY_SPLIT_A_END)
    b_stats, _ = _half(lambda d: str(d)[:10] >= DECAY_SPLIT_B_START)
    a_ok = isinstance(a_stats.get("net_sharpe"), (int, float)) and \
        a_stats["net_sharpe"] >= DECAY_FLOOR_NET_SHARPE
    b_ok = isinstance(b_stats.get("net_sharpe"), (int, float)) and \
        b_stats["net_sharpe"] >= DECAY_FLOOR_NET_SHARPE
    out["decay_gate"] = {
        "is_primary_readout": True,
        "floor_net_sharpe": DECAY_FLOOR_NET_SHARPE,
        "rule": "net Sharpe >= floor in BOTH halves, split by event ENTRY date",
        "measurement_basis": ("each half is measured on its ACTIVE window "
                              "[first entry, last exit]; measuring a half-sample "
                              "book across the full range deflates Sharpe by "
                              "~sqrt(active fraction) and would make the declared "
                              "floor harsher than declared. The diluted full-range "
                              "figure is reported alongside under "
                              "full_range_diluted."),
        "A_through_2020": a_stats, "B_from_2021": b_stats,
        "A_passes": a_ok, "B_passes": b_ok, "both_halves_pass": bool(a_ok and b_ok),
        "why_this_is_primary": ("insider buying is one of the most heavily published anomalies; "
                               "this program already measured the profitability cross-section "
                               "decaying post-2020, so a full-sample number that leans on the "
                               "pre-2021 half would be the same trap"),
    }
    _write(out, args.out)

    # -- CAR ------------------------------------------------------------------
    print("computing event CARs ...", file=sys.stderr)
    bt_probe = wf  # closures below reuse the memoized SPY series

    def adj_close_on(tk, d):
        try:
            bars = store.get_bars_asof(tk, _date.fromisoformat(str(d)[:10]), 5)
        except Exception:
            return None
        if not bars:
            return None
        px = bars[-1].get("adj_close")
        return float(px) if px else None

    def adj_open_on(tk, d):
        try:
            bars = store.get_bars_asof(tk, _date.fromisoformat(str(d)[:10]), 5)
        except Exception:
            return None
        target = str(d)[:10]
        bar = next((b for b in reversed(bars or []) if str(b.get("date"))[:10] == target), None)
        if bar is None:
            return None
        o, c, ac = bar.get("open"), bar.get("close"), bar.get("adj_close")
        try:
            o, c, ac = float(o), float(c), float(ac)
        except (TypeError, ValueError):
            return None
        return o * (ac / c) if min(o, c, ac) > 0 else None

    holds = sorted({CAR_HEADLINE_HOLD, *CAR_DIAGNOSTIC_HOLDS})
    car_rows = CAR.build_car_rows(
        events, entry_index_of, dates_all, adj_open_on, adj_close_on,
        lambda d: adj_open_on(MARKET_TICKER, d), lambda d: bt_probe.spy_close(d), holds,
    )
    car_all = CAR.aggregate(car_rows)
    out["car"] = {
        "headline_hold": CAR_HEADLINE_HOLD,
        "anchoring": "stock and SPY both at the entry-day adjusted OPEN; exit at adjusted close",
        "headline": car_all["by_hold"].get(CAR_HEADLINE_HOLD, {}).get("all"),
        "diagnostic_trajectory": {str(h): car_all["by_hold"].get(h, {}).get("all")
                                  for h in holds},
        "beta_adjusted_note": ("the beta_adj column is None by design: the trailing-beta variant "
                              "needs a pre-entry return history pass that this study does not "
                              "run. raw and market_adj (beta=1) are the reported columns."),
        "n_rows": car_all["n_rows"],
    }
    _write(out, args.out)

    # -- alive vs delisted ----------------------------------------------------
    alive_rows = [r for r in car_rows if not r["delisted_ever"]]
    del_rows = [r for r in car_rows if r["delisted_ever"]]
    ev_alive = [e for e in events if not e.delisted_ever]
    ev_del = [e for e in events if e.delisted_ever]
    stale = [t for t in full.round_trips if t["exit_reason"] == "max_hold_stale_price"]
    out["alive_vs_delisted"] = {
        "why": ("delisted names were over-represented in the preflight clusters (21.3% of events "
                "vs 15.7% of P-buys), so falling-knife behavior must be visible, not averaged"),
        "counts": {"alive_events": len(ev_alive), "delisted_events": len(ev_del),
                   "delisted_share_of_events": (round(len(ev_del) / len(events), 4)
                                                if events else None)},
        "car_hold60": {
            "alive": CAR.aggregate(alive_rows)["by_hold"].get(CAR_HEADLINE_HOLD, {}).get("all"),
            "delisted": CAR.aggregate(del_rows)["by_hold"].get(CAR_HEADLINE_HOLD, {}).get("all"),
        },
        "stale_price_exits": {
            "n": len(stale),
            "n_delisted_flagged": sum(1 for t in stale if t["delisted_ever"]),
            "mean_pnl": (float(np.mean([t["pnl"] for t in stale])) if stale else None),
            "note": ("exit at the LAST AVAILABLE adjusted close, exactly as peadmc/peadbt do "
                     "(pituniverse's declared delisting rule); the label is diagnostic only and "
                     "changes no price. Delisting PROCEEDS are unavailable and never fabricated."),
        },
    }
    _write(out, args.out)

    # -- 2022 bear ------------------------------------------------------------
    lo, hi = BEAR_2022
    bear_rows = [r for r in car_rows if lo <= str(r["entry_date"])[:10] <= hi]
    out["bear_2022"] = {
        "window": [lo, hi],
        "ambiguity_resolved": ("the brief did not say whether the row means the book's RETURNS "
                              "during the window or the events ENTERING in it, so BOTH are "
                              "reported; the returns reading matches peadmc's BEAR_LEGS"),
        "returns_during_window_hedged_net": wf.window_slice_summary(
            full.dates, full.equity_hedged_net, lo, hi),
        "events_entering_in_window": {
            "n_events": len({(r["ticker"], r["entry_date"]) for r in bear_rows}),
            "car_hold60": CAR.aggregate(bear_rows)["by_hold"].get(
                CAR_HEADLINE_HOLD, {}).get("all"),
        },
    }
    _write(out, args.out)

    # -- costs + 2x stress ----------------------------------------------------
    print("running 2x cost stress ...", file=sys.stderr)
    stressed = wf.run_book(events, args.start, args.end, stress_cost)
    trips = full.round_trips
    notional_sum = sum(abs(float(t.get("entry_notional") or 0.0)) for t in trips)
    one_way_bps = ((sum(float(t["cost"]) for t in trips) / 2.0) / notional_sum * 1e4
                   if notional_sum else None)
    s_trips = stressed.round_trips
    s_notional = sum(abs(float(t.get("entry_notional") or 0.0)) for t in s_trips)
    s_one_way = ((sum(float(t["cost"]) for t in s_trips) / 2.0) / s_notional * 1e4
                 if s_notional else None)
    out["costs"] = {
        "modeled_one_way_bps_at_our_size": one_way_bps,
        "modeled_total_cost_dollars": float(sum(float(t["cost"]) for t in trips)),
        "participation": {k: full.raw_summary.get(k) for k in
                          ("avg_participation", "median_participation", "max_participation",
                           "pct_capped")},
        "stress_2x": {
            "one_way_bps": s_one_way,
            "hedged_net": wf.summarize(stressed.dates, stressed.equity_hedged_net,
                                       round_trips=s_trips),
        },
        "realized_cost_caveat": (
            f"measured one-way cost on our live GP fills was ~{REALIZED_VS_MODELLED_MULT_OBSERVED}x "
            "the modelled figure (~52 bps vs ~15 bps). The 2x column is therefore NOT a worst "
            "case -- it is still optimistic relative to what we have actually paid."),
    }
    _write(out, args.out)

    # -- conclusion (DESCRIPTIVE ONLY) ---------------------------------------
    fs = out["full_sample"]["hedged_net"]
    hl = out["car"]["headline"] or {}
    ma = (hl.get("market_adj") or {})
    out["conclusion"] = (
        "EXPLORATORY insider cluster-buy event study (OFF-LEDGER; descriptive only, no GO/NO-GO, "
        "ledger untouched at N=12). "
        f"EVENTS: {len(events)} PIT-gated cluster events "
        f"({len(ev_alive)} alive / {len(ev_del)} delisted-ever). "
        f"CAR hold-{CAR_HEADLINE_HOLD} market-adjusted: mean {ma.get('mean')}, "
        f"t-stat {ma.get('t_stat')}, n {ma.get('n')}. "
        f"FULL SAMPLE hedged net: Sharpe {fs.get('net_sharpe')}, PF "
        f"{fs.get('profit_factor_daily')}, %positive months {fs.get('pct_positive_months')}, "
        f"maxDD {fs.get('max_drawdown')}, |aligned beta| {fs.get('aligned_beta')}. "
        f"DECAY GATE (primary, floor {DECAY_FLOOR_NET_SHARPE} in BOTH halves): "
        f"A(<={DECAY_SPLIT_A_END}) Sharpe {a_stats.get('net_sharpe')} -> "
        f"{'PASS' if a_ok else 'FAIL'}; B(>={DECAY_SPLIT_B_START}) Sharpe "
        f"{b_stats.get('net_sharpe')} -> {'PASS' if b_ok else 'FAIL'}; both halves: "
        f"{'PASS' if (a_ok and b_ok) else 'FAIL'}. "
        f"Modeled one-way cost {one_way_bps} bps; under 2x stress net Sharpe "
        f"{out['costs']['stress_2x']['hedged_net'].get('net_sharpe')} "
        f"(realized cost has run ~{REALIZED_VS_MODELLED_MULT_OBSERVED}x modelled, so even the "
        "stress column is optimistic). "
        "Coverage and a CAR t-stat are not an edge; nothing here is deployable and no "
        "registration is claimed.")
    _write(out, args.out)

    print("\n" + "=" * 78)
    print(f"events {len(events)} | alive {len(ev_alive)} delisted {len(ev_del)}")
    print(f"CAR-60 madj mean {ma.get('mean')} t {ma.get('t_stat')} n {ma.get('n')}")
    print(f"full hedged net Sharpe {fs.get('net_sharpe')} PF {fs.get('profit_factor_daily')} "
          f"%posM {fs.get('pct_positive_months')} maxDD {fs.get('max_drawdown')} "
          f"beta {fs.get('aligned_beta')}")
    print(f"DECAY A {a_stats.get('net_sharpe')} ({'PASS' if a_ok else 'FAIL'}) | "
          f"B {b_stats.get('net_sharpe')} ({'PASS' if b_ok else 'FAIL'})")
    print(f"cost {one_way_bps} bps one-way | 2x-stress Sharpe "
          f"{out['costs']['stress_2x']['hedged_net'].get('net_sharpe')}")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
