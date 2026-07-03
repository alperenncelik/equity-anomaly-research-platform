# Risk management

Hard limits are evaluated by **pure rules** (`risk/rule_engine.py`), never the
LLM (which only explains breaches). All limits are typed in `risk/config.py`
(`RiskLimits`, sourced from `config/settings.py`); defaults and env vars are in
[ENVIRONMENT.md](ENVIRONMENT.md).

## Checks (in order)

1. **Gross exposure** ≤ limit.
2. **Net exposure** (\|long − short\|) ≤ limit.
3. **Single position** ≤ limit.
4. **Max positions per strategy** — a two-leg pair counts as **one** position.
5. **Sector exposure** (net, directional) ≤ limit per sector. Sectors resolve via
   a static map with a cached-fundamentals (GICS) fallback (`risk/sectors.py`),
   so dynamic names are classified, not dropped to "Unknown".
6. **Pair exposure** — per-pair gross and total pairs gross.
7. **Correlation concentration** — flags distinct positions whose daily returns
   exceed the correlation limit (Polygon closes only, cached; opt-in via
   `RISK_CORRELATION_ENABLED`, default on).
8. **Maximum portfolio risk** — 1-day 95% **covariance VaR**: `z·√(wᵀΣw)` on
   signed dollar positions, with **EWMA (λ=0.94)** volatilities on a
   **Ledoit-Wolf** shrinkage correlation. Hedged pairs net to low VaR. Falls back
   to a fixed-vol estimate on short history.
9. **Maximum drawdown** — **realized**: simulate the book's historical equity
   curve from the same returns and take the worst peak-to-trough (falls back to a
   gross×15% proxy on short history).
10. **Regime** — no new positions in `risk_off`.

`RiskCheck` returns native floats (`var_95`, `max_drawdown`, `gross_exposure`,
`net_exposure`, `passed`, `violations`).

## Position sizing

Pairs are sized **dollar-neutral** (equal notional per leg) — the hedge ratio
drives the spread/z-score signal but is intentionally not used for sizing (robust
to noisy β; for typical pairs equal-dollar ≈ β-neutral). See the rationale in
`agents/portfolio_agent._build_pair_positions`. PEAD is LLM-sized within caps with
an equal-weight fallback (`risk/sizing.py`).

## Live monitor

`risk/live_monitor.py` runs every 60s in market hours: intraday drawdown →
flatten/alert; per-name adverse move → close. Limits come from `RiskLimits`.

## Automatic position exits

`risk/position_manager.manage_exits(broker, market_data, journal)` adds the
*normal* exits the stop-loss/drawdown path doesn't cover. It runs **every 60s
during market hours**, in `scheduler.live_risk_loop` right after
`run_live_risk_check()` (separate try-block; no graph node / topology change).

- **Pairs mean-reversion exit** — for each open pair (mapped from broker
  positions via the trade journal's `pair_id`), the spread z-score is recomputed
  by reusing `strategies.pairs_trading` helpers over the config windows. When
  `|z| ≤ PAIRS_Z_EXIT` (default 0.5) **both legs are closed** at market, resting
  orders are cancelled, the close is journaled, and a Telegram alert is sent.
- **PEAD holding-period exit** — a PEAD name held ≥ `PEAD_MAX_HOLD_DAYS`
  (default 10 trading days, weekday count from its journal open date) is closed.

Safety: **idempotent** (a closed position simply isn't in the next cycle's list),
DI throughout, native floats. On **any data error** (can't compute z, can't parse
a date, insufficient history) the position is **left open** — it never closes on
uncertainty — and the whole pass is wrapped so it can never crash the loop.

## Anti-stacking

`connectors.order_builder.drop_held_orders(orders, broker)` runs inside
`execute_node` before submission: it drops orders for tickers already open at the
broker, and skips **both** legs of a pair if either leg is held, so the daily run
can't pile a second lot onto an existing position. It **fails open** (submits
all) if positions can't be fetched, and logs every skip.
