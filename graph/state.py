"""
graph/state.py — Shared TypedDict state for the entire LangGraph pipeline.

Every node reads from and writes to this dict. LangGraph merges partial
updates automatically, so nodes only need to return the keys they change.
"""

from __future__ import annotations

from typing import Literal, NotRequired, Optional, TypedDict

# ── Sub-structures ────────────────────────────────────────────────────────────


class PairsSignal(TypedDict):
    pair: tuple[str, str]  # (leg_a, leg_b), e.g. ("GS", "MS")
    hedge_ratio: float  # beta in spread = leg_a - beta * leg_b (for two-leg sizing)
    z_score: float  # current spread z-score
    half_life: float  # OU mean-reversion half-life (days); 0 if not mean-reverting
    side: Literal["long", "short", "flat"]
    # side is the SPREAD direction:
    #   "long"  → spread below mean → LONG leg_a / SHORT leg_b
    #   "short" → spread above mean → SHORT leg_a / LONG leg_b
    confidence: float  # 0–1


class PEADSignal(TypedDict):
    ticker: str
    earnings_surprise_pct: float  # (actual EPS - consensus EPS) / |consensus EPS|
    revenue_surprise_pct: Optional[float]  # None when revenue data is unavailable (not 0)
    sentiment_score: Optional[float]  # FinBERT -1→+1; None when not computed (no transcript)
    drift_direction: Literal["long", "short", "skip"]
    confidence: float  # 0–1, blends surprise magnitude + revenue/sentiment agreement
    catalyst_date: str  # ISO date of earnings release


class MacroRegime(TypedDict):
    regime: Literal["risk_on", "risk_off", "neutral"]
    vix: float
    yield_curve_spread: float  # 10Y - 2Y, bps
    growth: float  # CFNAIMA3 (Chicago Fed activity index); >0 = above-trend
    confidence: float


class PortfolioSignal(TypedDict):
    ticker: str
    weight: float  # target portfolio weight, sum ≤ 1
    side: Literal["long", "short"]
    strategy: Literal["pairs", "pead", "gp"]
    size_usd: float  # notional

    # ── two-leg (statistical-arbitrage) linkage ──
    # Present only on pairs legs. The two legs of one pair share a pair_id and
    # carry opposite sides with equal notional (dollar-neutral). PEAD positions
    # omit these keys, so always read them with .get().
    pair_id: NotRequired[str]  # e.g. "GS-MS" — shared by both legs
    leg: NotRequired[Literal["a", "b"]]
    hedge_ratio: NotRequired[float]

    # ── /why rationale ──
    # Display-only, code-rendered rationale for the /why explainer (never LLM-produced).
    # PEAD/pairs reconstruct their figures at render time by joining back to the
    # pead_signals/pairs_signals state lists; the systematic gp factor book has no such
    # per-name source list, so each gp signal carries its own compact rationale here
    # (top/bottom-quintile gross profitability + GP value + sector). Absent on pead/pairs.
    figures: NotRequired[str]


class RiskCheck(TypedDict):
    passed: bool
    var_95: float  # 1-day 95% VaR in USD
    max_drawdown: float  # rolling 30-day max drawdown
    gross_exposure: float
    net_exposure: float  # signed long - short, in USD
    violations: list[str]  # human-readable list of any limit breaches


class Order(TypedDict):
    ticker: str
    side: Literal["buy", "sell"]
    qty: int
    order_type: Literal["market", "limit"]
    limit_price: Optional[float]
    strategy_tag: str  # for PnL attribution
    # OPTIONAL (execution mode, step B): Alpaca time_in_force. ABSENT -> "day" (byte-equivalent to
    # today's DAY market orders). Set to "cls" only for market_on_close (MOC). Never a limit here.
    time_in_force: NotRequired[str]


# ── Master State ──────────────────────────────────────────────────────────────


class HedgeFundState(TypedDict):
    # ── Set once per run ──
    run_date: str  # ISO date, set by scheduler at 06:00
    capital_usd: float  # account equity pulled from Alpaca

    # ── research_node output ──
    briefing: str  # LLM-generated market summary (markdown)

    # ── strategies_node output ──
    pairs_signals: list[PairsSignal]
    pead_signals: list[PEADSignal]
    macro_regime: MacroRegime
    # GP quality basket (live shadow-test) — populated only on a gp_rebalance run;
    # a list of PortfolioSignal dicts already sized (strategy="gp"). ABSENT otherwise.
    gp_signals: NotRequired[list[PortfolioSignal]]
    # Run kind: "daily" (default; pead/pairs) or "gp_rebalance" (monthly GP book).
    # Set by the scheduler job; ABSENT/None → treated as "daily".
    run_kind: NotRequired[str]

    # ── portfolio_node output ──
    portfolio_signals: list[PortfolioSignal]

    # ── risk_node output ──
    risk_check: RiskCheck

    # ── human_gate_node ──
    approved: Optional[bool]  # None = pending, True/False = decided
    approval_note: str  # trader comment from Telegram
    # OPTIONAL (execution mode, step B): UTC ISO timestamp stamped when the operator approves, so a
    # deferred in-session submission can validate the approval belongs to TODAY (refuse a stale one).
    approved_at: NotRequired[str]
    # Per-position approval: the tickers the trader selected to execute (a subset of
    # portfolio_signals). ABSENT/None → execute ALL (backward-compatible with the old
    # all-or-nothing approval and the offline pipeline). Native list[str] so it is
    # checkpoint/JSON-safe. The selection lives here in state so a future UI reuses it.
    selected_tickers: NotRequired[list[str]]

    # ── execute_node output ──
    orders: list[Order]
    execution_report: str  # summary of fills / errors
