"""
agents/portfolio_agent.py

Portfolio Agent — turns raw strategy signals into sized positions.

Allocation is split by what each strategy needs:

  * PAIRS (statistical arbitrage) is sized DETERMINISTICALLY into two
    dollar-neutral legs (long one name, short the other). Balancing two legs is
    a mechanical calculation, not a judgement call, so it does not go through the
    LLM — this is what makes the position genuinely market-neutral (the previous
    implementation collapsed a pair to a single leg).

  * PEAD (directional drift) still goes through the reasoning LLM
    (DeepSeek R1 671B), which is good at weighing surprise + sentiment + macro
    context. A deterministic equal-weight fallback is used if the LLM response
    can't be parsed, so the pipeline never crashes on a bad response.

Both paths respect the same hard caps (regime gross cap, 10% single-position,
max 3 positions per strategy), which the risk engine independently re-checks.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from agents.llm_client import chat
from ai.features import build_feature_set
from ai.providers import get_feature_registry
from risk.config import get_risk_limits
from risk.sizing import equal_weight, floor_to_cents, notional

if TYPE_CHECKING:
    from graph.state import MacroRegime, PairsSignal, PEADSignal, PortfolioSignal

log = logging.getLogger(__name__)

PORTFOLIO_BACKEND = "deepseek"  # R1 reasoner

# Regime-driven gross exposure caps (must stay <= risk engine's gross limit)
REGIME_GROSS_CAP = {"risk_on": 1.20, "neutral": 0.70, "risk_off": 0.0}

# Single-position cap and max-positions-per-strategy come from the shared risk
# config so portfolio construction and the risk engine cannot drift apart.
_LIMITS = get_risk_limits()
SINGLE_POSITION_CAP = _LIMITS.single_position_limit  # 10% of equity per leg/position
MAX_PER_STRATEGY = _LIMITS.max_positions_per_strategy  # max pairs, and max PEAD positions

SYSTEM_PROMPT = """You are the portfolio manager for a systematic hedge fund.
You reason over a PRECOMPUTED, AUTHORITATIVE feature set (PEAD signals, macro
regime, risk) — you do NOT recompute or invent any numbers. Pairs-trading
positions are sized separately, so allocate ONLY the PEAD signals here.

The surprises, sentiment, confidence and caps you are given are final. SELECT
and SIZE within the provided gross cap and limits, and JUSTIFY briefly. If a
feature block is marked unavailable, do not assume its values — note that in
your rationale.

Rules you MUST follow:
- Total gross exposure of your PEAD positions must not exceed the cap provided.
- No single position may exceed 10% of equity.
- Maximum 3 PEAD positions.
- In a risk_off regime, return an empty positions list.
- Size higher-confidence, higher-surprise signals larger, but stay diversified.

Respond ONLY with a JSON object of this exact shape, no prose, no markdown:
{
  "positions": [
    {"ticker": "NVDA", "weight": 0.05, "side": "long", "strategy": "pead", "size_usd": 5000}
  ],
  "rationale": "one short sentence"
}
weight is fraction of equity; size_usd = weight * equity. side is "long" or "short"."""


def build_portfolio(
    pairs_signals: list["PairsSignal"],
    pead_signals: list["PEADSignal"],
    macro_regime: "MacroRegime",
    briefing: str,
    capital_usd: float,
) -> list["PortfolioSignal"]:
    """
    Allocate capital across the incoming signals. Empty in risk_off regime.

    Pairs are expanded into balanced two-leg positions; PEAD is sized by the LLM
    within whatever gross budget the pairs leave behind.
    """
    regime = macro_regime["regime"]
    gross_cap = REGIME_GROSS_CAP.get(regime, 0.0)

    if gross_cap == 0.0 or capital_usd <= 0 or (not pairs_signals and not pead_signals):
        log.info(
            "[portfolio_agent] No allocation (regime=%s, signals=%d/%d)",
            regime,
            len(pairs_signals),
            len(pead_signals),
        )
        return []

    # ── 0. Assemble the authoritative feature set the agent reasons over ──────
    # Optional blocks (sentiment/options/insider) come from available providers
    # only; none are fabricated. Pure + offline-safe (inert providers no-op).
    optional_blocks = get_feature_registry().aggregate(
        {"pairs_signals": pairs_signals, "pead_signals": pead_signals}
    )
    feature_set = build_feature_set(
        pairs_signals=pairs_signals,
        pead_signals=pead_signals,
        macro_regime=macro_regime,
        optional_blocks=optional_blocks,
    )

    # ── 1. Deterministic, market-neutral pair legs ────────────────────────────
    pair_positions = _build_pair_positions(pairs_signals, capital_usd, gross_cap)
    pairs_gross = sum(p["size_usd"] for p in pair_positions)

    # ── 2. Directional PEAD, sized by the LLM reasoning over the feature set ──
    pead_gross_cap = max(0.0, gross_cap - pairs_gross / capital_usd)
    pead_positions = _build_pead_positions(
        pead_signals, macro_regime, briefing, capital_usd, pead_gross_cap, feature_set
    )

    positions = pair_positions + pead_positions
    log.info(
        "[portfolio_agent] Allocated %d pair leg(s) + %d PEAD position(s)",
        len(pair_positions),
        len(pead_positions),
    )
    return positions


# ── Pairs: deterministic two-leg sizing ───────────────────────────────────────


def _build_pair_positions(
    pairs: list["PairsSignal"], capital_usd: float, gross_cap: float
) -> list["PortfolioSignal"]:
    """
    Expand each pair signal into TWO opposite, equal-notional (dollar-neutral)
    legs. Spread side maps to legs as:
        side "long"  → long leg_a / short leg_b
        side "short" → short leg_a / long leg_b
    Legs are equally weighted and capped at the 10% single-position limit.

    SIZING DECISION — dollar-neutral (equal notional), NOT beta-weighted, by
    design. The hedge ratio (beta) drives the spread/z-score SIGNAL but is
    deliberately not used to size legs because: (1) beta is a noisy short-window
    OLS estimate (Kalman is still a stub) and sizing on it concentrates a leg
    when beta is large/unstable; (2) for typical cointegrated pairs beta ≈ the
    price ratio, so equal dollars is already ~beta-neutral (e.g. GS≈2·MS →
    equal $ ≈ +1A/−beta B shares); (3) equal notional preserves the "legs net to
    ~0" invariant the net-exposure / sector / pair-exposure checks rely on, and
    the covariance VaR + realized drawdown already price any residual factor
    risk. To switch to true beta-neutral later, hedge at the SHARE level in
    order_builder (qty_b = round(beta · qty_a)); beta is carried on each leg.
    """
    selected = sorted(
        (s for s in pairs if s["side"] in ("long", "short")),
        key=lambda s: s["confidence"],
        reverse=True,
    )[:MAX_PER_STRATEGY]
    if not selected:
        return []

    total_legs = 2 * len(selected)
    per_leg_weight = equal_weight(total_legs, gross_cap, SINGLE_POSITION_CAP)
    leg_size = notional(per_leg_weight, capital_usd)
    if leg_size <= 0:
        return []

    out: list["PortfolioSignal"] = []
    for s in selected:
        leg_a, leg_b = s["pair"]
        if s["side"] == "long":
            a_side, b_side = "long", "short"
        else:
            a_side, b_side = "short", "long"
        pair_id = f"{leg_a}-{leg_b}"
        hedge_ratio = float(s.get("hedge_ratio", 1.0))
        out.append(_leg(leg_a, a_side, per_leg_weight, leg_size, pair_id, "a", hedge_ratio))
        out.append(_leg(leg_b, b_side, per_leg_weight, leg_size, pair_id, "b", hedge_ratio))
    return out


def _leg(ticker, side, weight, size_usd, pair_id, leg, hedge_ratio) -> "PortfolioSignal":
    return {
        "ticker": str(ticker).upper(),
        "weight": round(float(weight), 4),
        "side": side,
        "strategy": "pairs",
        "size_usd": floor_to_cents(float(size_usd)),  # floor: never round over the cap
        "pair_id": pair_id,
        "leg": leg,
        "hedge_ratio": round(float(hedge_ratio), 4),
    }


# ── PEAD: LLM allocation with deterministic fallback ──────────────────────────


def _build_pead_positions(
    pead, macro, briefing, capital_usd, pead_gross_cap, feature_set=None
) -> list["PortfolioSignal"]:
    tradable = [s for s in pead if s["drift_direction"] in ("long", "short")]
    if not tradable or pead_gross_cap <= 0:
        return []

    user_prompt = _build_user_prompt(
        tradable, macro, briefing, capital_usd, pead_gross_cap, feature_set
    )
    try:
        raw = chat(
            backend=PORTFOLIO_BACKEND,
            system=SYSTEM_PROMPT,
            user=user_prompt,
            temperature=0.2,
            max_tokens=1500,
            json_mode=True,
        )
        positions = _parse_positions(raw, capital_usd, pead_gross_cap)
        if positions:
            return positions
        log.warning("[portfolio_agent] LLM returned no usable PEAD positions — falling back")
    except Exception as e:
        log.error("[portfolio_agent] R1 call/parse failed: %s — using equal-weight fallback", e)

    return _equal_weight_fallback(tradable, capital_usd, pead_gross_cap)


def _build_user_prompt(pead, macro, briefing, capital, gross_cap, feature_set=None) -> str:
    def _pct(x):
        return f"{x:.2%}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"

    def _num(x):
        return f"{x:.2f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"

    pead_lines = [
        f'  {s["ticker"]} eps_surprise={_pct(s.get("earnings_surprise_pct"))} '
        f'rev_surprise={_pct(s.get("revenue_surprise_pct"))} '
        f'sentiment={_num(s.get("sentiment_score"))} conf={_num(s.get("confidence"))} '
        f'dir={s["drift_direction"]}'
        for s in pead
    ]
    # Surface which optional feature blocks are unavailable so the agent does not
    # assume their values (precomputed-and-authoritative framing).
    unavailable = (
        feature_set.unavailable_blocks()
        if feature_set is not None
        else ["sentiment", "options", "insider"]
    )
    return (
        "These figures are PRECOMPUTED and AUTHORITATIVE — select and size, do not recompute.\n"
        f"Account equity: ${capital:,.0f}\n"
        f"Macro regime: {macro['regime']} (VIX {macro['vix']:.1f}, "
        f"curve {macro['yield_curve_spread']:.2f})\n"
        f"Gross exposure cap for PEAD positions: {gross_cap:.0%} of equity\n"
        f"Unavailable feature blocks (do not assume values): {unavailable}\n\n"
        f"PEAD signals ({len(pead)}):\n" + ("\n".join(pead_lines) or "  none") + "\n\n"
        f"Briefing context:\n{briefing[:800]}\n\n"
        "Allocate the PEAD signals now. Return JSON only."
    )


def _parse_positions(raw: str, capital_usd: float, gross_cap: float) -> list["PortfolioSignal"]:
    """Parse the LLM JSON into PEAD PortfolioSignals, enforcing the caps."""
    cleaned = raw.replace("```json", "").replace("```", "").strip()
    data = json.loads(cleaned)

    positions: list["PortfolioSignal"] = []
    for p in data.get("positions", []):
        try:
            if str(p.get("strategy", "pead")) == "pairs":
                continue  # pairs are sized deterministically, not by the LLM
            weight = float(p["weight"])
            size = float(p.get("size_usd", weight * capital_usd))
            size = min(size, capital_usd * SINGLE_POSITION_CAP)  # 10% single-position cap
            positions.append(
                {
                    "ticker": str(p["ticker"]).upper(),
                    "weight": round(weight, 4),
                    "side": "long" if p["side"] == "long" else "short",
                    "strategy": "pead",
                    # FLOOR (not round) so the capped size can never round back over the cap.
                    "size_usd": floor_to_cents(size),
                }
            )
        except (KeyError, ValueError, TypeError) as e:
            log.warning("[portfolio_agent] Skipping malformed position %s: %s", p, e)

    positions = positions[:MAX_PER_STRATEGY]
    return _trim_to_gross(positions, capital_usd, gross_cap)


def _equal_weight_fallback(pead, capital_usd, gross_cap) -> list["PortfolioSignal"]:
    """Equal-weight the top PEAD signals if the LLM fails."""
    pead_top = sorted(pead, key=lambda s: s.get("confidence", 0.0), reverse=True)[:MAX_PER_STRATEGY]
    if not pead_top:
        return []

    per_position_weight = equal_weight(len(pead_top), gross_cap, SINGLE_POSITION_CAP)
    size = notional(per_position_weight, capital_usd)
    out: list["PortfolioSignal"] = [
        {
            "ticker": s["ticker"],
            "weight": round(per_position_weight, 4),
            "side": s["drift_direction"],
            "strategy": "pead",
            "size_usd": size,
        }
        for s in pead_top
    ]
    log.info("[portfolio_agent] Equal-weight fallback produced %d PEAD position(s)", len(out))
    return out


def _trim_to_gross(positions, capital_usd, gross_cap) -> list["PortfolioSignal"]:
    """Scale positions down proportionally if their gross exceeds the budget."""
    budget = gross_cap * capital_usd
    gross = sum(p["size_usd"] for p in positions)
    if gross <= budget or gross <= 0:
        return positions
    factor = budget / gross
    for p in positions:
        p["size_usd"] = floor_to_cents(p["size_usd"] * factor)  # floor: never round over the cap
        p["weight"] = round(p["weight"] * factor, 4)
    return positions
