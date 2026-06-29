# Analytics

Append-only trade journal + pure metrics + benchmark/attribution reporting.
All numbers are native floats or `None`; undefined values are `None`, never
NaN/inf.

## Trade journal (`analytics/trade_journal.py`)

SQLite (`ANALYTICS_DB_PATH`). `execute_node` records every submitted order
(best-effort; a journal failure never blocks trading), **idempotent** on a
deterministic `client_order_id` so graph resumes don't double-record.

- `all_trades()` — every recorded order.
- `closed_round_trips()` — FIFO-matched long- and short-first round-trips with
  realized P&L per `(ticker, strategy_tag)`.
- `open_positions()` — net unmatched quantity + average price.
- `record_equity()` / `equity_curve()` — daily equity snapshots (fallback equity
  source for performance).

Inject `TradeJournal(db_path=...)` for tests; use `get_journal()` in production.

## Metrics (`analytics/metrics.py`, pure)

`daily_return, total_return, volatility, sharpe, sortino, max_drawdown, calmar,
win_rate, profit_factor`. Conventions: 252-day annualization, sample std
(ddof=1), `rf_daily = ANALYTICS_RF_ANNUAL/252`, min-sample gate
(`ANALYTICS_MIN_OBS`). Sortino downside-dev uses denominator N with MAR=rf_daily;
`profit_factor` returns `None` (not inf) when there are no losses.

## Performance (`analytics/performance.py`)

- `benchmark_comparison` — beta, Jensen alpha (annualized), excess return,
  tracking error, information ratio vs `ANALYTICS_BENCHMARK` (default SPY).
- `strategy_attribution` — realized P&L per strategy + shares (sum to total).
- `PerformanceReport.build()` — one JSON-serializable dict of the 11 headline
  metrics; degrades gracefully on short history.
- Equity curve: broker portfolio history if exposed, else journal snapshots.
- `format_report_summary()` — None-safe Telegram summary (sent at 15:30).
