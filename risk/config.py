"""
risk/config.py

Centralized, env-driven risk limits.

Every hard limit used by the rule engine, the live monitor, and portfolio
construction lives here in ONE place instead of being scattered as module
constants. Defaults reproduce the previously hard-coded values exactly, so
behaviour is unchanged unless an operator overrides a limit via .env.

    from risk.config import get_risk_limits
    limits = get_risk_limits()
    if gross_pct > limits.gross_exposure_limit: ...
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from config.settings import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RiskLimits:
    # ── Portfolio exposure ──
    gross_exposure_limit: float  # gross / capital
    net_exposure_limit: float  # |long - short| / capital
    single_position_limit: float  # per position / capital
    max_positions_per_strategy: int
    max_positions_gp: int  # separate cap for the many-name GP quality book

    # ── Maximum portfolio risk (parametric VaR budget) ──
    var_limit_pct: float  # 1-day 95% VaR / capital
    volatility_lookback: int

    # ── Return history for covariance VaR + realized drawdown ──
    returns_lookback: int  # trading days of closes to pull per ticker
    returns_min_obs: int  # minimum return observations to use history

    # ── Maximum drawdown protection (pre-trade estimate) ──
    max_drawdown_limit: float  # estimated worst-case drawdown / capital
    # Strategies the PRE-TRADE drawdown gate governs; others (the monthly-rotating gp
    # factor book) are exempt -- the static-hold estimate mis-fits them (see settings).
    max_drawdown_check_strategies: frozenset

    # ── Rolling high-water-mark drawdown monitor (live, account-level) ──
    rolling_drawdown_limit: float  # peak-to-trough equity decline that HALTS rebalances
    rolling_dd_liquidate: bool  # auto-liquidate on breach (default off)

    # ── Sector exposure (net, directional) ──
    sector_net_exposure_limit: float

    # ── Pair (statistical-arbitrage) exposure ──
    pair_total_exposure_limit: float  # total gross allocated to pairs / capital
    max_pair_gross: float  # gross of any single pair / capital

    # ── Correlation concentration check ──
    correlation_limit: float  # max |corr| between distinct positions
    correlation_lookback: int
    correlation_enabled: bool  # off by default (needs a price provider)
    # Strategies the pairwise-correlation gate governs; others (e.g. the diversified
    # gp factor book) are exempt -- correlated same-sector names are expected there.
    correlation_check_strategies: frozenset

    # ── Live (intraday) monitor ──
    intraday_loss_limit: float  # session drawdown → flatten/alert
    single_position_stop: float  # per-name adverse move → close
    # Strategies the per-name stop governs; others (the ~50-name monthly-rotating gp
    # factor book) are exempt -- a single name is ~2% of a diversified dollar/sector-
    # neutral book and the frozen backtest held names through the month with no per-name
    # stops (see settings). GP live risk = rolling HWM DD monitor + monthly rebalance.
    single_position_stop_strategies: frozenset
    liquidate_on_breach: bool
    live_max_plausible_loss_pct: float  # worse unrealised loss ⇒ treat as bad data
    live_close_max_attempts: int  # consecutive close attempts before circuit-breaker

    @classmethod
    def from_env(cls) -> "RiskLimits":
        s = get_settings()
        return cls(
            gross_exposure_limit=s.risk_gross_exposure_limit,
            net_exposure_limit=s.risk_net_exposure_limit,
            single_position_limit=s.risk_single_position_limit,
            max_positions_per_strategy=s.risk_max_positions_per_strategy,
            max_positions_gp=s.risk_max_positions_gp,
            var_limit_pct=s.risk_var_limit_pct,
            volatility_lookback=s.risk_volatility_lookback,
            returns_lookback=s.risk_returns_lookback,
            returns_min_obs=s.risk_returns_min_obs,
            max_drawdown_limit=s.risk_max_drawdown_limit,
            max_drawdown_check_strategies=frozenset(s.risk_max_drawdown_check_strategies),
            rolling_drawdown_limit=s.risk_rolling_drawdown_limit,
            rolling_dd_liquidate=s.risk_rolling_dd_liquidate,
            sector_net_exposure_limit=s.risk_sector_net_exposure_limit,
            pair_total_exposure_limit=s.risk_pair_total_exposure_limit,
            max_pair_gross=s.risk_max_pair_gross,
            correlation_limit=s.risk_correlation_limit,
            correlation_lookback=s.risk_correlation_lookback,
            correlation_enabled=s.risk_correlation_enabled,
            correlation_check_strategies=frozenset(s.risk_correlation_check_strategies),
            intraday_loss_limit=s.risk_intraday_loss_limit,
            single_position_stop=s.risk_single_position_stop,
            single_position_stop_strategies=frozenset(s.risk_single_position_stop_strategies),
            liquidate_on_breach=s.risk_liquidate_on_breach,
            live_max_plausible_loss_pct=s.risk_live_max_plausible_loss_pct,
            live_close_max_attempts=s.risk_live_close_max_attempts,
        )


# ── Shared singleton ───────────────────────────────────────────────────────────
_limits: RiskLimits | None = None
_lock = threading.Lock()


def get_risk_limits() -> RiskLimits:
    """Return the process-wide RiskLimits, building it on first use."""
    global _limits
    if _limits is None:
        with _lock:
            if _limits is None:
                _limits = RiskLimits.from_env()
                log.info("[risk.config] Loaded risk limits from environment")
    return _limits
