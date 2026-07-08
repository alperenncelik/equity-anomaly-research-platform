"""
risk/rule_engine.py

Hard risk limits — evaluated by pure rules, NOT by LLM.

All limits come from risk.config.RiskLimits (env-driven; defaults preserve the
previously hard-coded values). Checks, in order:

  1. Gross exposure        ≤ limit
  2. Net exposure          (|long - short|) ≤ limit
  3. Single position       ≤ limit
  4. Max positions/strategy (a two-leg pair counts as one)
  5. Sector exposure       (net, directional) ≤ limit per sector
  6. Pair exposure         (per-pair gross + total pairs gross) ≤ limits
  7. Correlation           between distinct positions (opt-in; needs prices)
  8. Maximum portfolio risk (1-day 95% VaR) ≤ limit
  9. Maximum drawdown      (pre-trade worst-case estimate) ≤ limit
 10. Regime                (no new positions in risk_off)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import numpy as np

from risk.config import RiskLimits, get_risk_limits
from risk.sectors import UNKNOWN, sector_of

if TYPE_CHECKING:
    from graph.state import MacroRegime, PortfolioSignal, RiskCheck

log = logging.getLogger(__name__)

# Relative tolerance on the exposure-limit boundary comparisons. Absorbs sub-cent
# float/rounding noise (e.g. a 10% position on a non-round equity landing at
# 10.0000005% after cent rounding) so a position sized AT a limit is not spuriously
# flagged — the abort seen in the run-2026-07-02 log. Deliberately tiny: it only
# swallows rounding, never a real loosening of the limit (a genuine 10.1% still breaches).
LIMIT_TOLERANCE = 1e-6


def _exceeds(value: float, limit: float) -> bool:
    """True when `value` is over `limit` by more than the rounding tolerance."""
    return value > limit * (1.0 + LIMIT_TOLERANCE)


def _to_float(value) -> float:
    """
    Coerce any numeric (including numpy scalar types such as numpy.float64)
    to a native Python float.

    numpy scalars are NOT serializable by the LangGraph Redis checkpointer
    (ormsgpack rejects them), so every numeric value written into the shared
    state must be a native float. This is the single choke point for that.
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def evaluate_risk(
    portfolio_signals: list["PortfolioSignal"],
    capital_usd: float,
    macro_regime: "MacroRegime",
    price_provider: Optional[object] = None,
    limits: Optional[RiskLimits] = None,
) -> "RiskCheck":
    """
    Run all risk checks against the proposed portfolio.

    Args:
        portfolio_signals: proposed positions (pairs legs carry a pair_id).
        capital_usd:       account equity.
        macro_regime:      current regime (risk_off blocks new positions).
        price_provider:    optional object with get_closes(ticker, lookback_days);
                           enables the correlation check. None → check skipped.
        limits:            override RiskLimits (defaults to the shared config).

    Returns a RiskCheck dict; passed=False with a plain-English violation per breach.
    """
    limits = limits or get_risk_limits()
    cap = capital_usd if capital_usd > 0 else 0.0
    violations: list[str] = []

    # ── 1. Gross exposure ─────────────────────────────────────────────────────
    gross = sum(abs(s["size_usd"]) for s in portfolio_signals)
    gross_pct = gross / cap if cap else 0.0
    if _exceeds(gross_pct, limits.gross_exposure_limit):
        violations.append(
            f"Gross exposure {gross_pct:.1%} exceeds limit {limits.gross_exposure_limit:.0%}"
        )

    # ── 2. Net exposure ───────────────────────────────────────────────────────
    net = sum(_signed(s) for s in portfolio_signals)
    net_pct = abs(net) / cap if cap else 0.0
    if _exceeds(net_pct, limits.net_exposure_limit):
        violations.append(
            f"Net exposure {net_pct:.1%} exceeds limit {limits.net_exposure_limit:.0%}"
        )

    # ── 3. Single position limit ──────────────────────────────────────────────
    for sig in portfolio_signals:
        pos_pct = abs(sig["size_usd"]) / cap if cap else 0.0
        if _exceeds(pos_pct, limits.single_position_limit):
            violations.append(
                f"{sig['ticker']}: position size {pos_pct:.1%} exceeds limit "
                f"{limits.single_position_limit:.0%}"
            )

    # ── 4. Max positions per strategy (a two-leg pair = one position) ─────────
    # The GP quality book is a diversified cross-section, so it has its own (larger)
    # cap; pead/pairs keep the default. The gate still fully applies to GP.
    for strat, count in _count_positions(portfolio_signals).items():
        cap_n = limits.max_positions_gp if strat == "gp" else limits.max_positions_per_strategy
        if count > cap_n:
            violations.append(f"Strategy '{strat}' has {count} positions — limit is {cap_n}")

    # ── 5. Sector exposure (net, directional) ─────────────────────────────────
    for sector, exposure in _sector_net_exposures(portfolio_signals, cap, price_provider).items():
        if _exceeds(abs(exposure), limits.sector_net_exposure_limit):
            violations.append(
                f"Sector '{sector}' net exposure {exposure:.1%} exceeds limit "
                f"{limits.sector_net_exposure_limit:.0%}"
            )

    # ── 6. Pair exposure (per-pair gross + total pairs gross) ─────────────────
    pair_grosses, pairs_total_pct = _pair_grosses(portfolio_signals, cap)
    if _exceeds(pairs_total_pct, limits.pair_total_exposure_limit):
        violations.append(
            f"Total pairs exposure {pairs_total_pct:.1%} exceeds limit "
            f"{limits.pair_total_exposure_limit:.0%}"
        )
    for pair_id, gpct in pair_grosses.items():
        if _exceeds(gpct, limits.max_pair_gross):
            violations.append(
                f"Pair '{pair_id}' gross {gpct:.1%} exceeds per-pair limit "
                f"{limits.max_pair_gross:.0%}"
            )

    # ── 7. Correlation concentration (opt-in; needs a price provider) ─────────
    # Scoped by strategy: governs only pead/pairs by default; the diversified gp factor
    # book is exempt (correlated same-sector names are expected). Every OTHER risk check
    # above/below still applies to gp.
    if limits.correlation_enabled and price_provider is not None:
        violations.extend(
            check_correlation(
                portfolio_signals,
                price_provider,
                limits.correlation_limit,
                limits.correlation_lookback,
                check_strategies=limits.correlation_check_strategies,
            )
        )

    # ── 8. Maximum portfolio risk — covariance VaR (95%, 1-day) ───────────────
    var_95 = compute_portfolio_var(portfolio_signals, price_provider, limits)
    var_limit = cap * limits.var_limit_pct
    if var_95 > var_limit:
        violations.append(
            f"VaR ${var_95:,.0f} exceeds limit ${var_limit:,.0f} "
            f"({limits.var_limit_pct:.0%} of capital)"
        )

    # ── 9. Maximum drawdown protection (realized historical estimate) ─────────
    # Always COMPUTE + report the full-book DD (visibility), but only ENFORCE the gate
    # for the governed strategies. The pre-trade static-hold/shortest-window estimate
    # mis-fits the monthly-rotating gp factor book (overestimates), so gp is exempt here;
    # its live DD control is the rolling high-water-mark monitor. pead/pairs unchanged.
    max_dd = compute_max_drawdown(portfolio_signals, cap, price_provider, limits)
    dd_governed = any(
        s.get("strategy") in limits.max_drawdown_check_strategies for s in portfolio_signals
    )
    if dd_governed and max_dd > limits.max_drawdown_limit:
        violations.append(
            f"Estimated max drawdown {max_dd:.1%} exceeds limit " f"{limits.max_drawdown_limit:.0%}"
        )

    # ── 10. Regime check ──────────────────────────────────────────────────────
    if macro_regime["regime"] == "risk_off" and portfolio_signals:
        violations.append(
            "New positions submitted during risk_off regime — strategies should have returned empty lists"
        )

    passed = len(violations) == 0

    # NOTE: every numeric below is coerced to a native Python float via _to_float.
    # numpy scalars (e.g. numpy.float64 from the VaR math) break the Redis
    # checkpoint serializer, so they must never reach state.
    return {
        "passed": bool(passed),
        "var_95": round(_to_float(var_95), 2),
        "max_drawdown": round(_to_float(max_dd), 4),
        "gross_exposure": round(_to_float(gross), 2),
        "net_exposure": round(_to_float(net), 2),
        "violations": violations,
    }


# ── Exposure helpers ────────────────────────────────────────────────────────────


def _signed(sig: "PortfolioSignal") -> float:
    """Signed notional: + for long, - for short."""
    size = abs(_to_float(sig["size_usd"]))
    return size if sig["side"] == "long" else -size


def _count_positions(signals: list["PortfolioSignal"]):
    """Count positions per strategy, collapsing each two-leg pair (legs sharing a
    pair_id) into a single position so the per-strategy cap isn't double-counted."""
    from collections import Counter

    counts: Counter = Counter()
    seen_pairs: set = set()
    for s in signals:
        pair_id = s.get("pair_id")
        if pair_id is not None:
            if pair_id in seen_pairs:
                continue
            seen_pairs.add(pair_id)
        counts[s["strategy"]] += 1
    return counts


def _sector_net_exposures(
    signals: list["PortfolioSignal"], cap: float, provider: Optional[object] = None
) -> dict[str, float]:
    """Net (signed) exposure per sector as a fraction of capital. Sectors are
    resolved via the static map with a cached-fundamentals fallback (provider).
    Genuinely "Unknown" sectors are excluded so unresolved tickers never trip
    the limit."""
    if not cap:
        return {}
    from collections import defaultdict

    by_sector: dict[str, float] = defaultdict(float)
    for s in signals:
        sector = sector_of(s["ticker"], provider)
        if sector == UNKNOWN:
            continue
        by_sector[sector] += _signed(s) / cap
    return dict(by_sector)


def _pair_grosses(signals: list["PortfolioSignal"], cap: float):
    """Return (per-pair gross fraction, total pairs gross fraction)."""
    if not cap:
        return {}, 0.0
    from collections import defaultdict

    grosses: dict[str, float] = defaultdict(float)
    for s in signals:
        pair_id = s.get("pair_id")
        if pair_id is None:
            continue
        grosses[pair_id] += abs(_to_float(s["size_usd"])) / cap
    total = sum(grosses.values())
    return dict(grosses), total


# ── Correlation check ───────────────────────────────────────────────────────────


def check_correlation(
    signals: list["PortfolioSignal"],
    price_provider,
    limit: float,
    lookback: int,
    check_strategies=None,
) -> list[str]:
    """
    Flag pairs of DISTINCT positions whose daily log returns are too correlated
    (concentration risk). The two legs of one pair share a pair_id and are
    expected to be correlated, so they are represented once (their "a" leg) and
    never compared against each other. Degrades to [] on any data error.

    `check_strategies` (set of strategy tags) scopes the gate: only signals whose
    strategy is in it participate in the correlation matrix. None = include ALL
    (backward-compatible). A diversified factor book (strategy="gp") is exempted this
    way -- correlated same-sector names are expected there and its risk is controlled
    by breadth + dollar/sector-neutrality, not pairwise decorrelation.
    """
    # One representative ticker per position (pair → its leg "a"), restricted to the
    # governed strategies.
    reps: dict[str, str] = {}
    for s in signals:
        if check_strategies is not None and s.get("strategy") not in check_strategies:
            continue
        pair_id = s.get("pair_id")
        if pair_id is not None:
            if s.get("leg") == "a":
                reps.setdefault(pair_id, s["ticker"])
        else:
            reps.setdefault(s["ticker"], s["ticker"])

    returns: dict[str, "np.ndarray"] = {}
    for key, ticker in reps.items():
        try:
            closes = price_provider.get_closes(ticker, lookback_days=lookback)
        except Exception as e:
            log.debug("[risk] correlation: no prices for %s: %s", ticker, e)
            continue
        arr = np.asarray(closes, dtype=float)
        if arr.size > 2 and np.all(arr > 0):
            returns[key] = np.diff(np.log(arr))

    keys = list(returns.keys())
    violations: list[str] = []
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = returns[keys[i]], returns[keys[j]]
            n = min(len(a), len(b))
            if n < 3:
                continue
            sa, sb = a[-n:], b[-n:]
            if float(np.std(sa)) == 0.0 or float(np.std(sb)) == 0.0:
                continue
            corr = float(np.corrcoef(sa, sb)[0, 1])
            if abs(corr) > limit:
                violations.append(
                    f"High correlation {corr:.2f} between {reps[keys[i]]} and "
                    f"{reps[keys[j]]} (limit {limit:.2f})"
                )
    return violations


# ── Risk estimation helpers ───────────────────────────────────────────────────

Z_95 = 1.645  # one-sided 95% normal quantile
EWMA_LAMBDA = 0.94  # RiskMetrics decay for EWMA volatility


def compute_portfolio_var(
    signals: list["PortfolioSignal"],
    price_provider: Optional[object] = None,
    limits: Optional[RiskLimits] = None,
) -> float:
    """
    1-day 95% portfolio VaR using the covariance of position P&L.

    VaR = Z95 * sqrt(wᵀ Σ w) where w is the signed DOLLAR position per ticker and
    Σ is a daily covariance matrix built from:
      * EWMA volatilities (RiskMetrics, lambda=0.94) on the diagonal, and
      * a Ledoit-Wolf shrinkage correlation structure off-diagonal.

    Because w carries the long/short sign, the two legs of a dollar-neutral pair
    largely cancel (low VaR) instead of being summed independently.

    Falls back to the per-strategy fixed-vol estimate when no price provider is
    given or history is insufficient. Always returns a native Python float.
    """
    if not signals:
        return 0.0
    limits = limits or get_risk_limits()
    if price_provider is None:
        return _var_fixed(signals)

    loaded = _load_returns(signals, price_provider, limits.returns_lookback, limits.returns_min_obs)
    if loaded is None:
        return _var_fixed(signals)
    tickers, R = loaded

    sigma = _ewma_vol(R)
    cov_lw = _ledoit_wolf_cov(R)
    # Rebuild Σ from EWMA vols on the Ledoit-Wolf correlation structure.
    diag = np.sqrt(np.maximum(np.diag(cov_lw), 1e-300))
    corr = cov_lw / np.outer(diag, diag)
    cov = np.outer(sigma, sigma) * corr

    w = np.array([_ticker_dollars(signals, t) for t in tickers], dtype=float)
    var_daily = float(w @ cov @ w)
    if not np.isfinite(var_daily):
        return _var_fixed(signals)
    var_daily = max(var_daily, 0.0)  # Σ is PSD; clamp tiny negative round-off
    return float(Z_95 * np.sqrt(var_daily))


def _var_fixed(signals: list["PortfolioSignal"]) -> float:
    """Per-strategy fixed-volatility VaR (independent sum). Conservative fallback
    used when price history is unavailable."""
    if not signals:
        return 0.0
    VOL_BY_STRATEGY = {"pairs": 0.12, "pead": 0.25}
    DAILY_FACTOR = float(1.0 / np.sqrt(252))
    weighted_vol = sum(
        abs(float(s["size_usd"])) * VOL_BY_STRATEGY.get(s["strategy"], 0.20) * DAILY_FACTOR
        for s in signals
    )
    return float(Z_95 * weighted_vol)


def _ticker_dollars(signals: list["PortfolioSignal"], ticker: str) -> float:
    """Net signed dollar position for a ticker (a name may appear in several
    signals, e.g. a pair leg plus a PEAD position)."""
    return float(sum(_signed(s) for s in signals if s["ticker"] == ticker))


def _load_returns(signals, price_provider, lookback: int, min_obs: int):
    """Pull cached closes and return (tickers, daily log-return matrix n×k), or
    None if any ticker lacks usable history. Lengths are aligned to the shortest."""
    tickers = sorted({s["ticker"] for s in signals})
    series: dict[str, "np.ndarray"] = {}
    for t in tickers:
        try:
            closes = price_provider.get_closes(t, lookback_days=lookback)
        except Exception as e:
            log.debug("[risk] VaR: no prices for %s: %s", t, e)
            return None
        arr = np.asarray(closes, dtype=float)
        if arr.size < min_obs + 1 or not np.all(np.isfinite(arr)) or not np.all(arr > 0):
            return None
        series[t] = np.diff(np.log(arr))
    n = min(r.size for r in series.values())
    if n < min_obs:
        return None
    R = np.column_stack([series[t][-n:] for t in tickers])
    return tickers, R


def _ewma_vol(R: "np.ndarray", lam: float = EWMA_LAMBDA) -> "np.ndarray":
    """EWMA (RiskMetrics) daily volatility per column, most-recent-weighted."""
    n = R.shape[0]
    w = lam ** np.arange(n - 1, -1, -1)  # last row (most recent) gets weight lam^0
    w = w / w.sum()
    mean = (w[:, None] * R).sum(axis=0)
    var = (w[:, None] * (R - mean) ** 2).sum(axis=0)
    return np.sqrt(np.maximum(var, 0.0))


def _ledoit_wolf_cov(R: "np.ndarray") -> "np.ndarray":
    """
    Ledoit-Wolf (2004) covariance shrinkage toward a scaled-identity target —
    well-conditioned and robust for small samples. Returns a k×k covariance.
    """
    X = R - R.mean(axis=0)
    n, p = X.shape
    S = (X.T @ X) / n
    mu = np.trace(S) / p
    d2 = np.sum((S - mu * np.eye(p)) ** 2) / p
    if d2 <= 0:
        return S
    # b̄² — dispersion of the per-observation outer products around S
    sq = 0.0
    for t in range(n):
        xt = X[t][:, None]
        sq += np.sum((xt @ xt.T - S) ** 2)
    b2 = min(sq / (n**2 * p), d2)
    a2 = d2 - b2
    return (b2 / d2) * mu * np.eye(p) + (a2 / d2) * S


def compute_max_drawdown(
    signals: list["PortfolioSignal"],
    capital_usd: float,
    price_provider: Optional[object] = None,
    limits: Optional[RiskLimits] = None,
) -> float:
    """
    Realized worst-case drawdown of the PROPOSED book over the return lookback.

    Simulates the portfolio's historical daily return series from the same cached
    closes used by the VaR (signed dollar weights → portfolio return per day),
    builds the equity curve, and returns the largest peak-to-trough decline.
    This reflects how the *actual* mix of longs/shorts would have drawn down,
    rather than rescaling gross exposure by a fixed factor.

    Falls back to the gross×15% proxy when no provider or history is given.
    Always returns a native Python float in [0, 1].
    """
    if not signals or not capital_usd:
        return 0.0
    limits = limits or get_risk_limits()
    if price_provider is None:
        return _drawdown_proxy(signals, capital_usd)

    loaded = _load_returns(signals, price_provider, limits.returns_lookback, limits.returns_min_obs)
    if loaded is None:
        return _drawdown_proxy(signals, capital_usd)
    tickers, R = loaded

    w = np.array([_ticker_dollars(signals, t) / capital_usd for t in tickers], dtype=float)
    simple = np.expm1(R)  # log → simple returns (exact equity path)
    r_port = simple @ w  # daily portfolio return (fraction of capital)
    equity = np.cumprod(1.0 + r_port)
    peak = np.maximum.accumulate(equity)
    drawdown = (equity - peak) / peak  # <= 0
    if drawdown.size == 0 or not np.all(np.isfinite(drawdown)):
        return _drawdown_proxy(signals, capital_usd)
    return float(min(max(-drawdown.min(), 0.0), 1.0))


def _drawdown_proxy(signals: list["PortfolioSignal"], capital_usd: float) -> float:
    """Fallback: gross exposure × assumed 15% worst-case adverse move."""
    if not signals or not capital_usd:
        return 0.0
    gross = sum(abs(s["size_usd"]) for s in signals)
    return min((gross * 0.15) / capital_usd, 1.0)
