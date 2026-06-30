# ML Phase 0 — data capture (feature → outcome)

Instrumentation to build a leak-free labeled dataset for later meta-labeling.
Status: capture hooks partially wired (`scheduler._reconcile_fills` already calls
`journal.update_outcomes(broker)`). Verify completeness against this spec before relying on it.

## Goal

Capture, per opened position, a point-in-time **feature snapshot** (X) at decision time and
its **realized outcome** (y) when the position closes. Leak-free: features are snapshotted
exactly as the system saw them and never back-edited.

## Storage — `ml_observations` table (separate from the orders table)

```
obs_id TEXT PK · run_date TEXT · opened_at TEXT · strategy TEXT ('pairs'|'pead')
ticker TEXT (PEAD: symbol; PAIRS: pair_id e.g. NVDA-AMD) · pair_id TEXT NULL
side TEXT · size_usd REAL · regime TEXT
features TEXT (JSON: all decision-time features, native floats or null) · feature_schema_version INT
-- outcome (NULL while open):
entry_price REAL · exit_price REAL · realized_pnl REAL · realized_return_pct REAL
holding_days INT · label TEXT ('win'|'loss'|'flat') · exit_reason TEXT · closed_at TEXT
status TEXT ('open'|'closed')
```

## Features to snapshot (from graph state at execute time; see graph/state.py)

- Common: strategy, side, size_usd, regime, vix, yield_curve_spread, growth, macro_confidence, run_date.
- PAIRS (PortfolioSignal.pair_id → PairsSignal): z_score, half_life, hedge_ratio, pairs_confidence. One row per pair.
- PEAD (PortfolioSignal.ticker → PEADSignal): earnings_surprise_pct, revenue_surprise_pct (may be None),
  sentiment_score (may be None), pead_confidence, drift_direction, catalyst_date. One row per ticker.
- Unavailable values stored as null — never 0.

## Methods (DI, native floats, idempotent)

- `record_observation(...)` — insert an `open` row with features at entry. Called from
  `execute_node` after orders built. Idempotent per (run_date, ticker/pair_id).
- `update_outcomes(broker)` — for `open` observations whose position has closed, compute the
  outcome from reconciled fills (pairs combine both legs), set `status='closed'`. Leave open
  if not yet reconciled. Idempotent (closed rows never rewritten).
- `export_observations()` — read helper for offline training.

## Wiring (additive call sites only)

- `execute_node`: after submit + journal.record loop → `journal.record_observation(...)`, wrapped (never blocks trading).
- Reconciliation: `journal.update_outcomes(broker)` wherever reconcile runs (12:00 / 15:30, and after manage_exits), wrapped.

## Tests (network-free, fakes)

record captures full vector incl. nulls; pairs→one row/pair, pead→one/ticker; update fills
outcome on close + combines pair legs + idempotent; still-open → NULL outcome; capture
failure never raises into execute_node / loop; export round-trips.

## Constraints

Additive; no topology/strategy-idea change; native floats / JSON-safe; DI; config via
settings; no fabricated data; `make test` + `make lint` green; conventional commits; English.

## Next (Phase 1+)

Phase 1 (offline, no 6-month wait): historical backfill of the same features + walk-forward
harness + meta-labeling classifier. Phase 2: shadow-mode scoring gate (additive agent).
Phase 3: monitoring + retrain. Live journal data = small but leak-free; backfill = large but
must be point-in-time correct (no look-ahead).
