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
import os
import threading
from dataclasses import dataclass

log = logging.getLogger(__name__)


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("[risk.config] %s=%r is not a number — using default %s", name, raw, default)
        return default


def _int(name: str, default: int) -> int:
    return int(_float(name, float(default)))


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class RiskLimits:
    # ── Portfolio exposure ──
    gross_exposure_limit: float        # gross / capital
    net_exposure_limit: float          # |long - short| / capital
    single_position_limit: float       # per position / capital
    max_positions_per_strategy: int

    # ── Maximum portfolio risk (parametric VaR budget) ──
    var_limit_pct: float               # 1-day 95% VaR / capital
    volatility_lookback: int

    # ── Return history for covariance VaR + realized drawdown ──
    returns_lookback: int              # trading days of closes to pull per ticker
    returns_min_obs: int               # minimum return observations to use history

    # ── Maximum drawdown protection (pre-trade estimate) ──
    max_drawdown_limit: float          # estimated worst-case drawdown / capital

    # ── Sector exposure (net, directional) ──
    sector_net_exposure_limit: float

    # ── Pair (statistical-arbitrage) exposure ──
    pair_total_exposure_limit: float   # total gross allocated to pairs / capital
    max_pair_gross: float              # gross of any single pair / capital

    # ── Correlation concentration check ──
    correlation_limit: float           # max |corr| between distinct positions
    correlation_lookback: int
    correlation_enabled: bool          # off by default (needs a price provider)

    # ── Live (intraday) monitor ──
    intraday_loss_limit: float         # session drawdown → flatten/alert
    single_position_stop: float        # per-name adverse move → close
    liquidate_on_breach: bool

    @classmethod
    def from_env(cls) -> "RiskLimits":
        return cls(
            gross_exposure_limit=_float("RISK_GROSS_EXPOSURE_LIMIT", 1.50),
            net_exposure_limit=_float("RISK_NET_EXPOSURE_LIMIT", 1.00),
            single_position_limit=_float("RISK_SINGLE_POSITION_LIMIT", 0.10),
            max_positions_per_strategy=_int("RISK_MAX_POSITIONS_PER_STRATEGY", 3),
            var_limit_pct=_float("RISK_VAR_LIMIT_PCT", 0.02),
            volatility_lookback=_int("RISK_VOLATILITY_LOOKBACK", 20),
            returns_lookback=_int("RISK_RETURNS_LOOKBACK", 252),
            returns_min_obs=_int("RISK_RETURNS_MIN_OBS", 30),
            max_drawdown_limit=_float("RISK_MAX_DRAWDOWN_LIMIT", 0.25),
            sector_net_exposure_limit=_float("RISK_SECTOR_NET_EXPOSURE_LIMIT", 0.40),
            pair_total_exposure_limit=_float("RISK_PAIR_TOTAL_EXPOSURE_LIMIT", 0.80),
            max_pair_gross=_float("RISK_MAX_PAIR_GROSS", 0.25),
            correlation_limit=_float("RISK_CORRELATION_LIMIT", 0.80),
            correlation_lookback=_int("RISK_CORRELATION_LOOKBACK", 60),
            correlation_enabled=_bool("RISK_CORRELATION_ENABLED", False),
            intraday_loss_limit=_float("RISK_INTRADAY_LOSS_LIMIT", 0.03),
            single_position_stop=_float("RISK_SINGLE_POSITION_STOP", 0.08),
            liquidate_on_breach=_bool("RISK_LIQUIDATE_ON_BREACH", False),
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
