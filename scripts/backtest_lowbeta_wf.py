"""scripts/backtest_lowbeta_wf.py — OFFLINE walk-forward validation of the
lowbeta (sector-neutral Betting-Against-Beta) hypothesis, H1 of
docs/research/hypothesis-proposals-2026-07.md, against the PRE-REGISTERED bars in
lowbeta/params.py (committed before the first run).

ORDER OF OPERATIONS (pre-registered):
  1. python scripts/probe_polygon_history.py --json results/polygon_history_probe.json
     → fixes the window start; commit the JSON.
  2. THIS script, with --start = the registered window start.

Run from the repo root (POLYGON_API_KEY + EODHD_API_KEY in .env):

    python scripts/backtest_lowbeta_wf.py --start 2022-01-01 --end 2026-06-30 \
        --json lowbeta_wf.json

Sectors come from EODHD fundamentals (current snapshot — a DISCLOSED non-PIT
caveat; GICS sectors change rarely) and are cached to data/lowbeta_sectors.json
so reruns are network-free. --sector-file overrides. Names without a sector are
EXCLUDED (reported), never guessed. First run pays ~455 one-time price fetches
(on-disk cached thereafter).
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
from lowbeta.params import (  # noqa: E402
    EMBARGO_DAYS,
    MARKET_TICKER,
    MAX_DD_BOUND,
    STEP_DAYS,
    TEST_DAYS,
    TRAIN_DAYS,
)
from lowbeta.walkforward import LowBetaWalkForward  # noqa: E402
from statarb.data_panel import build_panel  # noqa: E402
from statarb.universe import DEFAULT_UNIVERSE_FILE, load_universe  # noqa: E402

DEFAULT_SECTOR_CACHE = "data/lowbeta_sectors.json"


def _fmt(x, pct=False):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return "n/a"
    return f"{x * 100:+.2f}%" if pct else f"{x:.2f}"


def load_sectors(md, tickers: list[str], path: str | None, cache_path: str) -> dict:
    """Sector per ticker: --sector-file if given, else the on-disk cache, else
    one-time EODHD fundamentals fetch (then cached). Missing → None (excluded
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


def print_report(res) -> None:
    print("\n" + "=" * 92)
    print(
        f"LOWBETA (BAB) WALK-FORWARD — train {res.train_days}d / embargo "
        f"{res.embargo_days}d / test {res.test_days}d / step {res.step_days}d"
    )
    print("=" * 92)
    print(
        f"{'fold':>4} {'OOS window':>25} {'best':>12} {'IS':>7} {'OOSs':>7} {'OOSret':>9} {'β':>6}"
    )
    print("-" * 92)
    for fr in res.folds:
        f = fr.fold
        combo = f"w{fr.best_params['beta_window']}/b{fr.best_params['n_buckets']}"
        print(
            f"{f['index']:>4} {f['oos_start'] + '→' + f['oos_end']:>25} {combo:>12} "
            f"{_fmt(fr.is_metric):>7} {_fmt(fr.oos.get('net_sharpe')):>7} "
            f"{_fmt(fr.oos.get('net_return'), pct=True):>9} {_fmt(fr.oos.get('aligned_beta')):>6}"
        )
    for sk in res.skipped:
        print(f"  · SKIPPED: {sk.get('reason')}")
    s = res.stitched_summary or {}
    if not s:
        print("No completed folds — nothing to stitch (nothing fabricated).")
        return
    print("-" * 92)
    print(
        f"STITCHED OOS: net Sharpe {_fmt(s.get('net_sharpe'))} | net {_fmt(s.get('net_return'), pct=True)} "
        f"| PF {_fmt(s.get('profit_factor'))} | maxDD {_fmt(s.get('max_drawdown'), pct=True)} "
        f"| %pos {_fmt(s.get('pct_positive_windows'))} | aligned β {_fmt(s.get('aligned_beta'))}"
    )
    print(f"Stress (same combos, never re-selected): {res.stress}")
    print(f"Param stability: {res.param_stability}")
    r = res.regime or {}
    print(
        f"Regime gate [{r.get('bear_leg')}] bear Sharpe {_fmt(r.get('bear_net_sharpe'))} "
        f"(n={r.get('n_bear_days')}) → {r.get('label')}"
    )
    print("-" * 92)
    for c in (res.verdict or {}).get("checks", []):
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"  [{mark}] {c['name']}: {c['actual']} (need {c['direction']} {c['threshold']})")
    go = (res.verdict or {}).get("go")
    print(f"PRE-REGISTERED VERDICT: {'GO ✅' if go else 'NO-GO ❌'}")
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

    # panel needs beta history before the first fold; 252 covers the largest window
    panel = build_panel(md, tickers, args.start, args.end, lookback_days=252 + 30)
    wf = LowBetaWalkForward(panel, sectors, cost_model=CostModel.from_settings(settings))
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
        print(f"written → {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
