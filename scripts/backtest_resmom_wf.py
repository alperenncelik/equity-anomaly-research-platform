"""scripts/backtest_resmom_wf.py -- OFFLINE walk-forward validation of the
resmom (sector-neutral, dollar-neutral residual momentum) hypothesis, H2 of
docs/research/hypothesis-proposals-2026-07.md, against the PRE-REGISTERED bars in
resmom/params.py (committed before the first run).

The data window was registered BEFORE the first hypothesis run of this
program cycle (results/polygon_history_probe.json): --start must be the
registered 2022-01-01.

Run from the repo root (POLYGON_API_KEY + EODHD_API_KEY in .env):

    python scripts/backtest_resmom_wf.py --start 2022-01-01 --end 2026-06-30 \
        --json resmom_wf.json

Sectors come from the same EODHD snapshot cache the lowbeta run built
(data/lowbeta_sectors.json -- one shared universe sector map; a DISCLOSED
non-PIT caveat; GICS sectors change rarely). --sector-file overrides. Names
without a sector are EXCLUDED (reported), never guessed. Prices reuse the
on-disk cache (no new fetches after the lowbeta run).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from backtest.cache import wrap_if_enabled  # noqa: E402
from backtest.costs import CostModel  # noqa: E402
from config.settings import get_settings  # noqa: E402
from connectors.market_data import get_market_data_service  # noqa: E402
from resmom.params import (  # noqa: E402
    EMBARGO_DAYS,
    MARKET_TICKER,
    MAX_DD_BOUND,
    RESID_WINDOW,
    STEP_DAYS,
    TEST_DAYS,
    TRAIN_DAYS,
)
from resmom.walkforward import ResMomWalkForward  # noqa: E402
from statarb.data_panel import build_panel  # noqa: E402
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402

DEFAULT_SECTOR_CACHE = "data/lowbeta_sectors.json"  # shared universe sector snapshot


def _fmt(x, pct=False):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return "n/a"
    return f"{x * 100:+.2f}%" if pct else f"{x:.2f}"


def load_sectors(md, tickers: list[str], path: str | None, cache_path: str) -> dict:
    """Sector per ticker: --sector-file if given, else the on-disk cache, else
    one-time EODHD fundamentals fetch (then cached). Missing -> None (excluded
    downstream, reported here)."""
    if path:
        with open(path) as f:
            return json.load(f)
    cached: dict = {}
    if os.path.exists(cache_path):
        with open(cache_path) as f:
            cached = json.load(f)
    missing = [tk for tk in tickers if tk not in cached]
    for tk in missing:
        try:
            fund = md.get_fundamentals(tk) or {}
            cached[tk] = fund.get("sector")
        except Exception:
            cached[tk] = None
    if missing:
        os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
        with open(cache_path, "w") as f:
            json.dump(cached, f, indent=0, sort_keys=True)
    return cached


def _combo_label(params: dict) -> str:
    return f"{params['form_start_m']}-{params['form_end_m']}/b{params['n_buckets']}"


def print_report(res) -> None:
    print("\n" + "=" * 92)
    print(
        f"RESMOM (residual momentum) WALK-FORWARD -- train {res.train_days}d / embargo "
        f"{res.embargo_days}d / test {res.test_days}d / step {res.step_days}d"
    )
    print("=" * 92)
    print(
        f"{'fold':>4} {'OOS window':>25} {'best':>10} {'IS':>7} {'OOSs':>7} "
        f"{'OOSret':>9} {'beta':>6}"
    )
    print("-" * 92)
    for fr in res.folds:
        f = fr.fold
        print(
            f"{f['index']:>4} {f['oos_start'] + '->' + f['oos_end']:>25} "
            f"{_combo_label(fr.best_params):>10} "
            f"{_fmt(fr.is_metric):>7} {_fmt(fr.oos.get('net_sharpe')):>7} "
            f"{_fmt(fr.oos.get('net_return'), pct=True):>9} {_fmt(fr.oos.get('aligned_beta')):>6}"
        )
    for sk in res.skipped:
        print(f"  - SKIPPED: {sk.get('reason')}")
    s = res.stitched_summary or {}
    if not s:
        print("No completed folds -- nothing to stitch (nothing fabricated).")
        return
    print("-" * 92)
    print(
        f"STITCHED OOS: net Sharpe {_fmt(s.get('net_sharpe'))} | net {_fmt(s.get('net_return'), pct=True)} "
        f"| PF {_fmt(s.get('profit_factor'))} | maxDD {_fmt(s.get('max_drawdown'), pct=True)} "
        f"| %pos {_fmt(s.get('pct_positive_windows'))} | aligned beta {_fmt(s.get('aligned_beta'))} "
        f"| worst month {_fmt(s.get('worst_oos_month_return'), pct=True)}"
    )
    print(f"Stress (same combos, never re-selected): {res.stress}")
    print(f"Param stability: {res.param_stability}")
    r = res.regime or {}
    print(
        f"Regime gate [{r.get('bear_leg')}] bear Sharpe {_fmt(r.get('bear_net_sharpe'))} "
        f"(n={r.get('n_bear_days')}) -> {r.get('label')}"
    )
    d = res.diagnostics or {}
    raw = d.get("raw_momentum_oos") or {}
    print(
        f"Diag (a) RAW momentum, same OOS blocks, {_combo_label(raw.get('combo', {})) if raw.get('combo') else 'n/a'}: "
        f"net Sharpe {_fmt(raw.get('net_sharpe'))} | net {_fmt(raw.get('net_return'), pct=True)} "
        f"| beta {_fmt(raw.get('aligned_beta'))} | raw beats residual: {d.get('raw_beats_residual')}"
    )
    print(
        f"Diag (b) per-fold aligned beta: "
        f"{[(row['fold'], row['aligned_beta']) for row in d.get('per_fold_aligned_beta', [])]} "
        f"| constant sign (H1 leak signature): {d.get('beta_sign_constant')}"
    )
    print("-" * 92)
    for c in (res.verdict or {}).get("checks", []):
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"  [{mark}] {c['name']}: {c['actual']} (need {c['direction']} {c['threshold']})")
    go = (res.verdict or {}).get("go")
    print(f"PRE-REGISTERED VERDICT: {'GO' if go else 'NO-GO'}")
    print("=" * 92)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", required=True, help="registered window start (see probe)")
    ap.add_argument("--end", required=True)
    ap.add_argument("--universe-file", default=DEFAULT_UNIVERSE_FILE)
    ap.add_argument("--sector-file", default=None)
    ap.add_argument("--train-days", type=int, default=TRAIN_DAYS)
    ap.add_argument("--test-days", type=int, default=TEST_DAYS)
    ap.add_argument("--step-days", type=int, default=STEP_DAYS)
    ap.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    ap.add_argument("--max-dd", type=float, default=MAX_DD_BOUND)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    settings = get_settings()
    md = wrap_if_enabled(get_market_data_service())
    tickers = load_universe(args.universe_file)
    if MARKET_TICKER not in tickers:
        tickers = tickers + [MARKET_TICKER]

    sectors = load_sectors(md, tickers, args.sector_file, DEFAULT_SECTOR_CACHE)
    n_missing = sum(1 for tk in tickers if tk != MARKET_TICKER and not sectors.get(tk))
    print(
        f"universe: {len(tickers) - 1} names + {MARKET_TICKER}; sector missing for "
        f"{n_missing} (EXCLUDED, not guessed)"
    )

    # panel needs residual-regression history before the first fold
    panel = build_panel(md, tickers, args.start, args.end, lookback_days=RESID_WINDOW + 30)
    wf = ResMomWalkForward(panel, sectors, cost_model=CostModel.from_settings(settings))
    res = wf.run(
        args.start,
        train_days=args.train_days,
        test_days=args.test_days,
        step_days=args.step_days,
        embargo_days=args.embargo_days,
        max_dd=args.max_dd,
    )
    print_report(res)

    if args.json:
        with open(args.json, "w") as f:
            json.dump(res.to_dict(), f, indent=1)
        print(f"written -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
