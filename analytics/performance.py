"""
analytics/performance.py — benchmark comparison, strategy attribution, and a
single PerformanceReport orchestrator.

Dependencies are injected (journal, market_data, alpaca) — no hidden globals.
Every value returned is a native Python float or None (NaN/inf → None), so the
report is JSON / Redis-checkpoint safe and degrades gracefully on short history.

Equity-curve source: Alpaca portfolio history if the connector exposes it
(get_portfolio_history()), otherwise the daily equity snapshots persisted in the
journal (TradeJournal.equity_curve()).

Benchmark alignment note: MarketDataService.get_closes() returns bare closes
(no dates), so strategy and benchmark daily returns are aligned by their common
TRAILING overlap (both are consecutive trading-day series). When dated series
are available, align_returns_by_date() does an exact date intersection.
"""

from __future__ import annotations

import logging
import math
import os

import numpy as np

from analytics import metrics as M

log = logging.getLogger(__name__)


def _benchmark_symbol() -> str:
    return os.getenv("ANALYTICS_BENCHMARK") or "SPY"


def _fmt_pct(x) -> str:
    return f"{x * 100:.2f}%" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def _fmt_num(x) -> str:
    return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def format_report_summary(report: dict) -> str:
    """Short, None-safe Telegram summary of a PerformanceReport. Reads every
    field via .get() so a partial report (early days, short history) never
    raises."""
    r = report or {}
    lines = [
        "📈 **Performance**",
        f"Total return: {_fmt_pct(r.get('total_return'))} | Sharpe: {_fmt_num(r.get('sharpe'))}",
        f"Max drawdown: {_fmt_pct(r.get('max_drawdown'))} | Sortino: {_fmt_num(r.get('sortino'))}",
        f"vs {r.get('benchmark_symbol', '?')}: beta {_fmt_num(r.get('beta'))} | "
        f"alpha {_fmt_pct(r.get('alpha'))} | IR {_fmt_num(r.get('information_ratio'))}",
        f"Win rate: {_fmt_pct(r.get('win_rate'))} | Profit factor: {_fmt_num(r.get('profit_factor'))}",
    ]
    by_strategy = ((r.get("attribution") or {}).get("by_strategy")) or {}
    if by_strategy:
        parts = ", ".join(
            f"{k} ${(v or {}).get('realized_pnl') or 0:,.0f}" for k, v in by_strategy.items()
        )
        lines.append(f"Realized P&L: {parts}")
    return "\n".join(lines)


# ── alignment ────────────────────────────────────────────────────────────────


def align_returns_by_date(a_by_date: dict, b_by_date: dict):
    """Exact date intersection → (np.array a, np.array b) over sorted common dates."""
    common = sorted(set(a_by_date) & set(b_by_date))
    a = np.array([float(a_by_date[d]) for d in common], dtype=float)
    b = np.array([float(b_by_date[d]) for d in common], dtype=float)
    return a, b


def _align_trailing(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    n = min(a.size, b.size)
    return a[-n:], b[-n:]


# ── benchmark comparison ─────────────────────────────────────────────────────


def benchmark_comparison(
    strategy_returns, benchmark_returns, rf_annual: float | None = None
) -> dict:
    """
    Beta / Jensen alpha / excess return / tracking error / information ratio of
    strategy returns vs a benchmark. Inputs are daily-return series; they are
    aligned by trailing overlap. Returns all-None below the minimum sample.
    """
    r, rb = _align_trailing(strategy_returns, benchmark_returns)
    keys = ("beta", "alpha", "excess_return", "tracking_error", "information_ratio")
    blank = {k: None for k in keys}

    min_obs = M._min_obs()
    if r.size < min_obs or rb.size < min_obs:
        return blank

    rf_d = M._rf_daily(rf_annual)
    var_b = float(np.var(rb, ddof=1))
    if var_b == 0:
        return blank
    beta = float(np.cov(r, rb, ddof=1)[0, 1] / var_b)

    # Jensen alpha (daily) annualized by 252
    alpha_daily = (float(np.mean(r)) - rf_d) - beta * (float(np.mean(rb)) - rf_d)
    alpha = alpha_daily * M.TRADING_DAYS

    active = r - rb
    excess_return = float(np.mean(active)) * M.TRADING_DAYS
    te_daily = float(np.std(active, ddof=1))
    tracking_error = te_daily * math.sqrt(M.TRADING_DAYS)
    information_ratio = (
        (float(np.mean(active)) / te_daily * math.sqrt(M.TRADING_DAYS)) if te_daily != 0 else None
    )

    return {
        "beta": M._safe(beta),
        "alpha": M._safe(alpha),
        "excess_return": M._safe(excess_return),
        "tracking_error": M._safe(tracking_error),
        "information_ratio": M._safe(information_ratio),
    }


# ── strategy attribution ─────────────────────────────────────────────────────


def strategy_attribution(journal) -> dict:
    """
    Realized P&L per strategy (pairs vs pead) from the journal's closed
    round-trips, plus each strategy's share of total realized P&L. The
    per-strategy P&Ls sum exactly to total_realized_pnl.
    """
    trips = journal.closed_round_trips()
    by_strategy: dict[str, float] = {}
    for t in trips:
        strat = t.get("strategy") or "unknown"
        by_strategy[strat] = by_strategy.get(strat, 0.0) + float(t["pnl"])

    total = float(sum(by_strategy.values()))
    out = {}
    for strat, pnl in by_strategy.items():
        share = (pnl / total) if total != 0 else None
        out[strat] = {"realized_pnl": M._safe(pnl), "share": M._safe(share)}

    return {"by_strategy": out, "total_realized_pnl": M._safe(total)}


# ── equity-curve source ──────────────────────────────────────────────────────


def get_equity_curve(journal, alpaca=None) -> list[float]:
    """Equity values (oldest→newest). Prefer Alpaca portfolio history when the
    connector exposes it; otherwise the journal's daily snapshots."""
    if alpaca is not None and hasattr(alpaca, "get_portfolio_history"):
        try:
            hist = alpaca.get_portfolio_history()
            vals = [float(x) for x in (hist or []) if x is not None]
            if len(vals) >= 2:
                return vals
        except Exception as e:
            log.debug("[performance] alpaca portfolio history unavailable: %s", e)
    return [row["equity"] for row in journal.equity_curve() if row["equity"] is not None]


def snapshot_equity(journal, alpaca) -> None:
    """Persist today's account equity into the journal (best-effort)."""
    try:
        journal.record_equity(alpaca.get_account_equity())
    except Exception as e:
        log.warning("[performance] equity snapshot failed (non-fatal): %s", e)


# ── orchestrator ─────────────────────────────────────────────────────────────


class PerformanceReport:
    """
    Builds one JSON-serializable dict of all headline metrics. Inject the
    journal (required) and optionally market_data (benchmark prices) and alpaca
    (equity curve). Missing/short data yields None for the affected metrics
    rather than raising.
    """

    # The 11 headline metrics (others, e.g. excess_return/tracking_error and
    # attribution, are included as extras).
    HEADLINE = (
        "total_return",
        "volatility",
        "sharpe",
        "sortino",
        "max_drawdown",
        "calmar",
        "win_rate",
        "profit_factor",
        "beta",
        "alpha",
        "information_ratio",
    )

    def __init__(
        self,
        journal,
        market_data=None,
        alpaca=None,
        rf_annual: float | None = None,
        benchmark: str | None = None,
    ) -> None:
        self.journal = journal
        self.market_data = market_data
        self.alpaca = alpaca
        self.rf_annual = rf_annual
        self.benchmark = benchmark or _benchmark_symbol()

    def build(self) -> dict:
        equity = get_equity_curve(self.journal, self.alpaca)
        returns = M.daily_return(equity)
        trips = self.journal.closed_round_trips()

        report: dict = {
            "benchmark_symbol": self.benchmark,
            "n_equity_obs": int(len(equity)),
            "n_round_trips": int(len(trips)),
            # portfolio metrics
            "total_return": M.total_return(equity),
            "volatility": M.volatility(returns),
            "sharpe": M.sharpe(returns, self.rf_annual),
            "sortino": M.sortino(returns, self.rf_annual),
            "max_drawdown": M.max_drawdown(equity),
            "calmar": M.calmar(returns, equity, self.rf_annual),
            # trade metrics
            "win_rate": M.win_rate(trips),
            "profit_factor": M.profit_factor(trips),
            # benchmark metrics (default None)
            "beta": None,
            "alpha": None,
            "excess_return": None,
            "tracking_error": None,
            "information_ratio": None,
            # attribution
            "attribution": strategy_attribution(self.journal),
        }

        bench = self._benchmark_block(returns)
        report.update(bench)
        return report

    @staticmethod
    def format_summary(report: dict) -> str:
        return format_report_summary(report)

    def _benchmark_block(self, returns) -> dict:
        keys = ("beta", "alpha", "excess_return", "tracking_error", "information_ratio")
        if self.market_data is None or np.asarray(returns).size == 0:
            return {k: None for k in keys}
        try:
            closes = self.market_data.get_closes(self.benchmark, lookback_days=len(returns) + 5)
            bench_returns = M.daily_return(closes)
        except Exception as e:
            log.debug("[performance] benchmark prices unavailable: %s", e)
            return {k: None for k in keys}
        return benchmark_comparison(returns, bench_returns, self.rf_annual)
