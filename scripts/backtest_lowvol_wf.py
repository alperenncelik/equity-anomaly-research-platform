"""scripts/backtest_lowvol_wf.py -- C1 / H1b defensive low-volatility walk-forward
(lowvol/params.py, ledger #10, N=10). Runs ONCE over the registered window on the episode-keyed
PIT tier1+2 universe with TOTAL-RETURN pricing. Reports the pre-registered verdict, per-window
regime gate (SPY<200dMA + Q4-2018/2020-crash/2022 legs), the idio-vol and beta-scaled (section
-8) diagnostics, stress columns, and the DSR at N=10.

Run via the prefetch launcher with total_return pricing:

    BACKTEST_PRICE_SOURCE=eodhd BACKTEST_PRICE_ADJUSTMENT=total_return \
      venv/bin/python scripts/run_prefetched.py scripts/backtest_lowvol_wf.py \
      --start 2015-01-01 --end 2026-06-30 --json results/lowvol_wf.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scipy.stats import kurtosis, skew  # noqa: E402

from analytics import metrics as M  # noqa: E402
from analytics.regime_buckets import analyze  # noqa: E402
from backtest.cache import DEFAULT_CACHE_DIR, wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from lowvol.params import (  # noqa: E402
    BEAR_LEGS,
    DSR_GO_THRESHOLD,
    DSR_TRIAL_COUNT_N,
    LOW_N_LEGS,
    MARKET_TICKER,
    MAX_DD_BOUND,
    REGIME_GATE_SPY_BELOW_200MA,
    UNIVERSE_SNAPSHOT_DIR,
    UNIVERSE_TIERS,
    VOL_WINDOWS,
)
from lowvol.walkforward import LowVolWalkForward  # noqa: E402
from pituniverse.membership import load_tiers  # noqa: E402
from statarb.data_panel import build_panel  # noqa: E402
from stats.deflated_sharpe import deflated_sharpe_ratio  # noqa: E402

SECTOR_CACHE = "data/pit_lowvol_sectors.json"


def _fmt(x, pct=False):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return "n/a"
    return f"{x * 100:+.2f}%" if pct else f"{x:.2f}"


def _combo(p: dict) -> str:
    return f"v{p['vol_window']}/b{p['n_buckets']}"


def load_sectors(md, tickers: list[str]) -> dict:
    """Sector per ticker: on-disk cache, else one-time EODHD fundamentals fetch (then cached).
    Missing -> None (excluded downstream). Mirrors the resmom driver."""
    cached: dict = {}
    if os.path.exists(SECTOR_CACHE):
        with open(SECTOR_CACHE) as f:
            cached = json.load(f)
    missing = [tk for tk in tickers if tk not in cached]
    for tk in missing:
        try:
            cached[tk] = (md.get_fundamentals(tk) or {}).get("sector")
        except Exception:
            cached[tk] = None
    if missing:
        os.makedirs(os.path.dirname(SECTOR_CACHE) or ".", exist_ok=True)
        with open(SECTOR_CACHE, "w") as f:
            json.dump(cached, f, indent=0, sort_keys=True)
    return cached


def _dsr_from_stitched(net_returns: list[float]) -> dict:
    """DSR at N=DSR_TRIAL_COUNT_N from the stitched daily net returns. sharpe_std estimated from
    the ledger's completed observed Sharpes (de-annualized). Per-observation Sharpe, skew and
    NON-excess kurtosis of the daily series."""
    r = [float(x) for x in net_returns]
    if len(r) < 20:
        return {"dsr": None, "note": "too few OOS days for DSR"}
    mean = statistics.fmean(r)
    sd = statistics.pstdev(r)
    if sd <= 0:
        return {"dsr": None, "note": "degenerate std"}
    sr_obs = mean / sd
    sk = float(skew(r, bias=False))
    ku = float(kurtosis(r, fisher=False, bias=False))  # non-excess (normal = 3)
    ledger = json.load(open("results/test_ledger.json"))
    obs = [
        e["observed_oos_sharpe_annual"] / (M.TRADING_DAYS**0.5)
        for e in ledger.get("entries", [])
        if isinstance(e.get("observed_oos_sharpe_annual"), (int, float))
    ]
    sharpe_std = statistics.pstdev(obs) if len(obs) > 1 else abs(sr_obs) or 1e-6
    dsr = deflated_sharpe_ratio(sr_obs, len(r), sk, ku, DSR_TRIAL_COUNT_N, sharpe_std)
    return {
        "dsr": dsr,
        "N": DSR_TRIAL_COUNT_N,
        "sr_per_obs": sr_obs,
        "skew": sk,
        "kurtosis": ku,
        "T": len(r),
        "sharpe_std_used": sharpe_std,
        "go_threshold": DSR_GO_THRESHOLD,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--snapshot-dir", default=UNIVERSE_SNAPSHOT_DIR)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    settings = get_settings()
    cost = CostModel.from_settings(settings)
    membership = load_tiers(args.snapshot_dir, UNIVERSE_TIERS)
    tickers = sorted(membership.all_names())
    if MARKET_TICKER not in tickers:
        tickers.append(MARKET_TICKER)
    print(f"PIT tier{UNIVERSE_TIERS} universe: {len(tickers)} names", file=sys.stderr)

    md = wrap_if_enabled(get_market_data_service(), cache_dir=DEFAULT_CACHE_DIR, enabled=True)
    sectors = load_sectors(md, tickers)
    n_none = sum(1 for tk in tickers if not sectors.get(tk))
    print(f"sectors: {len(tickers) - n_none}/{len(tickers)} known ({n_none} None)", file=sys.stderr)

    panel = build_panel(md, tickers, args.start, args.end, lookback_days=max(VOL_WINDOWS) + 30)
    wf = LowVolWalkForward(panel, sectors, cost_model=cost, membership=membership)
    res = wf.run(args.start)

    s = res.stitched_summary

    # -- regime gate on the stitched OOS (per-window: SPY<200dMA + the three legs) ----
    def spy_asof(d, n):
        return md.get_closes_asof(MARKET_TICKER, d, n)

    regime = {}
    if len(res.stitched_dates) >= 2:
        regime = analyze(
            res.stitched_dates,
            res.stitched_equity_net,
            spy_asof,
            legs=BEAR_LEGS,
            max_dd=MAX_DD_BOUND,
        )
    dsr = _dsr_from_stitched(res.stitched_net_return)

    gate = regime.get("all_weather_gate", {})
    below = gate.get("spy_below_200ma_net_sharpe")
    all_weather = isinstance(below, (int, float)) and below >= REGIME_GATE_SPY_BELOW_200MA
    bars_go = bool(res.verdict.get("go"))
    dsr_ok = isinstance(dsr.get("dsr"), (int, float)) and dsr["dsr"] >= DSR_GO_THRESHOLD
    final_go = bars_go and dsr_ok and all_weather

    # ---------- report (printed verdict) ----------
    print("\n" + "=" * 96)
    print(
        f"LOWVOL (C1/H1b) WALK-FORWARD -- train {res.train_days}d / embargo {res.embargo_days}d "
        f"/ test {res.test_days}d / step {res.step_days}d | TOTAL-RETURN | PIT tier{UNIVERSE_TIERS}"
    )
    print("=" * 96)
    print(
        f"{'fold':>4} {'OOS window':>25} {'best':>9} {'IS':>7} {'OOSs':>7} {'OOSret':>9} {'beta':>6}"
    )
    print("-" * 96)
    for fr in res.folds:
        f = fr.fold
        print(
            f"{f['index']:>4} {f['oos_start'] + '->' + f['oos_end']:>25} "
            f"{_combo(fr.best_params):>9} {_fmt(fr.is_metric):>7} {_fmt(fr.oos.get('net_sharpe')):>7} "
            f"{_fmt(fr.oos.get('net_return'), pct=True):>9} {_fmt(fr.oos.get('aligned_beta')):>6}"
        )
    for sk in res.skipped:
        print(f"  - SKIPPED: {sk.get('reason')}")
    print(
        f"STITCHED OOS: net Sharpe {_fmt(s.get('net_sharpe'))} | net {_fmt(s.get('net_return'), pct=True)} "
        f"| PF {_fmt(s.get('profit_factor'))} | maxDD {_fmt(s.get('max_drawdown'), pct=True)} "
        f"| %pos {_fmt(s.get('pct_positive_windows'))} | aligned beta {_fmt(s.get('aligned_beta'))} "
        f"| worst month {_fmt(s.get('worst_oos_month_return'), pct=True)}"
    )
    print(f"Stress (same combos, never re-selected): {res.stress}")
    print(f"Param stability: {res.param_stability}")
    # regime gate
    print(
        f"Regime gate (SPY<200dMA net Sharpe): {_fmt(below)} (n={gate.get('spy_below_200ma_n_days')}) "
        f"-> {'all-weather (>=0)' if all_weather else 'NOT all-weather (<0)'}"
    )
    for name in BEAR_LEGS:
        b = (regime.get("calendar_legs") or {}).get(name)
        lown = " [LOW-N, never sole basis]" if name in LOW_N_LEGS else ""
        if b:
            print(f"  leg {name}: net Sharpe {_fmt(b.get('net_sharpe'))} n={b.get('n_days')}{lown}")
        else:
            print(f"  leg {name}: (no OOS days){lown}")
    # diagnostics (reported, never selected)
    d = res.diagnostics
    print(
        f"Diag (a) IDIO-vol sort @{_combo(d.get('primary_combo', {}))}: net Sharpe "
        f"{_fmt((d.get('idio_vol_sort') or {}).get('net_sharpe'))} beta {_fmt((d.get('idio_vol_sort') or {}).get('aligned_beta'))} "
        f"(vs total-vol headline {_fmt(d.get('headline_net_sharpe'))})"
    )
    print(
        f"Diag (b) NO-sector-neutral: net Sharpe {_fmt((d.get('no_sector_neutral') or {}).get('net_sharpe'))} "
        f"beta {_fmt((d.get('no_sector_neutral') or {}).get('aligned_beta'))}"
    )
    print(
        f"Diag (c) BETA-SCALED (section-8 comparison): net Sharpe {_fmt((d.get('beta_scaled_section8') or {}).get('net_sharpe'))} "
        f"beta {_fmt((d.get('beta_scaled_section8') or {}).get('aligned_beta'))}  "
        f"| per-fold beta {[(r['fold'], round(r['aligned_beta'], 3) if isinstance(r['aligned_beta'], (int, float)) else None) for r in d.get('per_fold_aligned_beta', [])]} "
        f"| constant sign (section-8 leak signature): {d.get('beta_sign_constant')}"
    )
    print(
        f"DSR (Bailey-Lopez de Prado, N={DSR_TRIAL_COUNT_N}): {_fmt(dsr.get('dsr'))} "
        f"(need >= {DSR_GO_THRESHOLD}) | sr/obs {_fmt(dsr.get('sr_per_obs'))} skew {_fmt(dsr.get('skew'))} "
        f"kurt {_fmt(dsr.get('kurtosis'))} T {dsr.get('T')}"
    )
    print("-" * 96)
    for c in res.verdict.get("checks", []):
        print(
            f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}: {c['actual']} (need {c['direction']} {c['threshold']})"
        )
    print(
        f"GATES: bars {'PASS' if bars_go else 'FAIL'} | DSR {'PASS' if dsr_ok else 'FAIL'} | "
        f"all-weather {'PASS' if all_weather else 'FAIL'}"
    )
    print(f"PRE-REGISTERED VERDICT: {'GO' if final_go else 'NO-GO'}")
    print("=" * 96)

    if args.json:
        payload = res.to_dict()
        payload["regime"] = regime
        payload["dsr"] = dsr
        payload["gates"] = {"bars_go": bars_go, "dsr_ok": dsr_ok, "all_weather": all_weather}
        payload["final_verdict"] = "GO" if final_go else "NO-GO"
        payload["n_universe"] = len(tickers)
        payload["window"] = [args.start, args.end]
        payload["pricing"] = os.getenv("BACKTEST_PRICE_ADJUSTMENT", "?")
        payload["cost_note"] = (
            "Registered 5 bps/side slippage, commission-free (CostModel matches SLIPPAGE_BPS). "
            "The registered ADV participation cap (10%) and sqrt-impact are NON-BINDING for the "
            "liquid tier1+2 universe (1%-of-capital positions are ~1e-4 of ADV), so they have no "
            "effect on C1 -- disclosed."
        )
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(payload, f, indent=1, default=float)
        print(f"Wrote {args.json}", file=sys.stderr)


if __name__ == "__main__":
    main()
