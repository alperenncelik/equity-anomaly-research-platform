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
