# Backtest engine (OFFLINE / dev-only)

`backtest/` is a deterministic, point-in-time backtester for the **pairs**
strategy. Like `ml/`, it is **never imported by the live scheduler/image** — it is
a developer tool run from `scripts/backtest_pairs.py`. It does not change any live
trading behavior.

## What it does

For each business day `D` in `[start, end]`, using **only** data available on/before
`D` (`MarketDataService.get_closes_asof(<=D)` — no look-ahead):

1. **Mark + exit** open pair positions via the shared risk overlay
   (`risk/pairs_rules.pairs_exit_reason`, priority order):
   - `stop_loss` — `|z| >= PAIRS_Z_STOP` (spread diverging, not reverting);
   - `cointegration_break` — re-validated coint p-value `> COINT_P_THRESHOLD`
     (the pair stopped being a pair);
   - `mean_reversion` — `|z| <= PAIRS_Z_EXIT` (profit realization);
   - `max_hold` — `BACKTEST_MAX_HOLD_DAYS` safety cap;
   - `end_of_backtest` — final-day flush.
   A `None`/unavailable z or coint p never forces an exit (no closing on missing data).
2. **Enter** new positions from the as-of signals — the same gates/math as
   `run_pairs_strategy` (cointegration, hedge ratio, z-score, half-life, confidence
   are **reused** from `strategies/pairs_trading.py`, not reimplemented), one per
   pair, capped by `RISK_MAX_POSITIONS_PER_STRATEGY`. The risk overlay also caps
   ENTRY at `PAIRS_Z_ENTRY <= |z| < PAIRS_Z_STOP` (a blown-out spread is skipped).
3. **Record** gross- and net-of-cost equity.

The same `risk/pairs_rules` helper drives the **live** exits
(`risk/position_manager.manage_exits`), so live and backtest can't drift.

Sizing is **beta-neutral**: gross notional per pair = `BACKTEST_POSITION_NOTIONAL_PCT
× initial capital`, split so `q_b = beta × q_a`. A pair's P&L = `direction × q_a ×
Δspread` (`direction = +1` long spread, `-1` short).

## Transaction costs

`backtest/costs.py::CostModel` charges every simulated fill (entry **and** exit, both
legs):

```
slippage   = notional × slippage_bps / 1e4
commission = max(min_commission, shares × commission_per_share + notional × commission_bps / 1e4)
```

The **gross** path prices fills at the mid (no cost); the **net** path subtracts the
cost. **The headline result is always NET**, with gross reported side by side.
Defaults model Alpaca equities (commission-free) with a small slippage; tune via
`config/settings.py` (`backtest_*`) or the script flags.

## Metrics

Reuses `analytics/metrics.py` + `analytics/performance.py` (`benchmark_comparison`
vs `SPY`) — total return, volatility, Sharpe, Sortino, max drawdown, Calmar, win
rate, profit factor, beta/alpha/IR — **net of costs**. Every value is a native
float / JSON-safe (`None` when undefined).

## Correctness & known limitations (read this)

- **Point-in-time, asserted.** `get_closes_asof(D)` returns only bars dated `<= D`.
  `tests/test_backtest.py` asserts the invariant directly: extending the future
  never changes a past day's equity or trades.
- **Survivorship bias (acknowledged).** The universe is the **fixed**
  `CANDIDATE_PAIRS` list in `strategies/pairs_trading.py` — no delisted names, no
  point-in-time index membership. Results are optimistic for that reason; the
  summary prints this caveat.
- **Corporate actions.** Polygon `adjusted=true` back-adjusts for splits/dividends
  that occurred *after* `D` (standard backtest convention; price *levels* carry a
  mild look-ahead, ratios/spreads do not).
- **No fabrication.** A pair without enough history on `D` is **skipped**, not
  guessed.
- **Regime overlay not replayed** (no point-in-time macro) — runs assume `risk_on`.

## On-disk price cache

`backtest/cache.py::DiskCachedPriceProvider` wraps the `MarketDataService` (only in
the backtest script — the live path never sees it) and memoizes every point-in-time
pull to a human-inspectable JSON file:

```
data/backtest_cache/<ticker>/<end_date>_<lookback>.json   # [101.2, 101.9]
data/backtest_cache/<ticker>/closes_<lookback>.json
```

`data/` is gitignored — cache files are never committed. A None/empty provider result
is stored as JSON `null` (a sentinel) so a known-missing as-of date is **not
refetched**, yet stays distinguishable from "not cached" (no file). The **first full
run still pays the one-time Polygon fetch; every rerun after that is instant** (zero
upstream calls). Use `--no-cache` to bypass, `--cache-dir` to relocate it. The script
prints a one-line `Price cache: H hits, M misses, F files` summary at the end.

## Run it

```bash
# needs POLYGON_API_KEY in the env / .env; matplotlib from requirements-dev.txt
python scripts/backtest_pairs.py --start 2023-01-01 --end 2023-12-31
python scripts/backtest_pairs.py --start 2023-01-01 --end 2023-12-31 \
    --slippage-bps 10 --capital 100000 --out bt.png --json bt.json
python scripts/backtest_pairs.py --start 2023-01-01 --end 2023-12-31 --no-cache
```

Writes a gross-vs-net equity + drawdown chart (PNG) and, optionally, a JSON dump of
the full result (dates, both equity curves, round-trips, summary).
