# ML data capture (Phase 0)

Instrumentation that builds a **leak-free labeled dataset** for later
meta-labeling: `X` = features known at decision time → `y` = realized outcome.
It is purely additive — it never changes the pipeline, strategies, or the
existing `trades` table / reconciliation.

## Leak-free rule

Features are snapshotted **at decision time, exactly as the system saw them, and
NEVER back-edited**. Only the outcome columns are written — once — when the
position closes. Unavailable features are stored as `null`, never coerced to `0`.

## Schema — `ml_observations` (separate table in `analytics/trade_journal.py`)

| Column | Notes |
|--------|-------|
| `obs_id` | PK; deterministic `uuid5(run_date\|strategy\|ticker)` → idempotent inserts |
| `run_date`, `opened_at` | decision date + UTC ISO timestamp |
| `strategy` | `pairs` \| `pead` |
| `ticker` | PEAD: the symbol; PAIRS: the `pair_id` (e.g. `NVDA-AMD`) |
| `pair_id` | pairs only, else NULL |
| `side`, `size_usd`, `regime` | |
| `features` | JSON of all decision-time features (native floats or `null`) |
| `feature_schema_version` | `FEATURE_SCHEMA_VERSION` (starts at 1) |
| `entry_price`, `exit_price` | outcome; NULL while open (pairs leave price NULL) |
| `realized_pnl`, `realized_return_pct` | outcome; return = pnl ÷ entry notional |
| `holding_days` | trading (weekday) days held |
| `label` | `win` \| `loss` \| `flat` |
| `exit_reason`, `closed_at` | |
| `status` | `open` \| `closed` |

**Features captured** (`build_observations`, pure): common — `strategy, side,
size_usd, regime, vix, yield_curve_spread, growth, macro_confidence, run_date`;
PAIRS (one row per pair) — `z_score, half_life, hedge_ratio, pairs_confidence`;
PEAD (one row per ticker) — `earnings_surprise_pct, revenue_surprise_pct (may be
null), sentiment_score (may be null), pead_confidence, drift_direction,
catalyst_date`.

## Call sites (additive)

- **Capture (open):** `execute_node` → `journal.record_observation(...)` after
  orders are submitted/journaled, built from `portfolio_signals + pairs_signals +
  pead_signals + macro_regime`. Best-effort + idempotent — never blocks trading.
- **Outcome (close):** `journal.update_outcomes(broker)` wherever fills reconcile
  — `_reconcile_fills` (12:00), `job_closing` (15:30), and after `manage_exits`
  in the 60s live cycle. Writes the outcome only when the position is flat at the
  broker AND its closing fills are reconciled; pairs combine both legs. Idempotent
  (a closed row is never rewritten); leaves a row open if not yet reconciled —
  never guesses.

## Exporting the dataset

```python
from analytics.trade_journal import get_journal
rows = get_journal().export_observations()   # list[dict]; features parsed to a dict
# each row: {obs_id, run_date, strategy, ticker, features={...}, label, realized_pnl, ...}
```

Filter to `status == "closed"` for a trainable `(X=features, y=label/return)` set;
`feature_schema_version` lets you migrate across schema changes.
