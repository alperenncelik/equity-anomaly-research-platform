"""
backtest/ — OFFLINE, deterministic backtest engine (dev-only).

This package is NEVER imported by the live scheduler/image (like ml/). It replays
the pure pairs-trading signal logic POINT-IN-TIME over a historical date range,
using only data available on/before each simulated day (MarketDataService
.get_closes_asof — no look-ahead), simulates fills with a configurable transaction
-cost model, and reports gross- and net-of-cost performance reusing
analytics/metrics.py + analytics/performance.py.

Known limitations (documented, not hidden):
  * Survivorship bias: the universe is the FIXED CANDIDATE_PAIRS list hardcoded in
    strategies/pairs_trading.py — no delisted names, no point-in-time membership.
  * Corporate-action adjustment: Polygon adjusted closes are back-adjusted for
    splits/dividends that occurred after the simulated day (standard backtest
    convention, but a mild look-ahead in price levels — ratios are unaffected).
  * Macro regime overlay is not replayed (no point-in-time macro); runs assume a
    constant "risk_on" regime.

Entrypoint: scripts/backtest_pairs.py.
"""
