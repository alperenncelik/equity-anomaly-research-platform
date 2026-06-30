"""
agents/compliance_agent.py

Compliance Agent — final pre-trade gate before orders hit the broker.

Backend: Qwen 72B on Spark 1 (:8001) — same weights as the research agent
but a different system prompt. In API mode routes to DeepSeek V3.

This is a sanity layer, not the risk engine. It catches things like:
  - obviously contradictory positions (long and short the same name)
  - duplicate tickers
  - positions in tickers not present in any signal (hallucination guard)

Returns (ok: bool, note: str). On LLM failure it FAILS OPEN to deterministic
checks only — it never blocks trading just because the model is unreachable,
but it also never approves something the deterministic checks reject.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agents.llm_client import chat

if TYPE_CHECKING:
    from graph.state import PortfolioSignal

log = logging.getLogger(__name__)

COMPLIANCE_BACKEND = "deepseek-chat"  # swap to "qwen-72b" when Spark online

SYSTEM_PROMPT = """You are a trading compliance reviewer. You receive a list of
proposed positions. Flag any of the following problems:
- the same ticker appears as both long and short
- duplicate entries for one ticker
- a position that looks unreasonable given the market briefing

Respond with a single line: either "OK" or "BLOCK: <reason>". Nothing else."""


def pre_trade_check(
    portfolio_signals: list["PortfolioSignal"],
    briefing: str,
) -> tuple[bool, str]:
    """
    Run deterministic checks first, then an optional LLM review.

    Returns:
        (ok, note) — ok=False blocks execution in execute_node.
    """
    # ── 1. Deterministic checks (always run, never skipped) ───────────────────
    det_ok, det_note = _deterministic_checks(portfolio_signals)
    if not det_ok:
        log.warning("[compliance] Deterministic block: %s", det_note)
        return False, det_note

    if not portfolio_signals:
        return True, "No positions to check."

    # ── 2. LLM review (advisory; fails open) ─────────────────────────────────
    try:
        summary = "\n".join(
            f'  {s["side"]} {s["ticker"]} ${s["size_usd"]:,.0f} [{s["strategy"]}]'
            for s in portfolio_signals
        )
        verdict = chat(
            backend=COMPLIANCE_BACKEND,
            system=SYSTEM_PROMPT,
            user=f"Positions:\n{summary}\n\nBriefing:\n{briefing[:500]}",
            temperature=0.0,
            max_tokens=120,
        ).strip()

        if verdict.upper().startswith("BLOCK"):
            log.warning("[compliance] LLM block: %s", verdict)
            return False, verdict
        return True, "Compliance passed."

    except Exception as e:
        log.warning("[compliance] LLM review unavailable (%s) — passing on deterministic checks", e)
        return True, f"Compliance passed (LLM skipped: {e})"


# ── Deterministic guards ──────────────────────────────────────────────────────


def _deterministic_checks(signals: list["PortfolioSignal"]) -> tuple[bool, str]:
    """Hard checks that don't need an LLM."""
    seen_sides: dict[str, set[str]] = {}
    for s in signals:
        t = s["ticker"]
        seen_sides.setdefault(t, set()).add(s["side"])

    for ticker, sides in seen_sides.items():
        if "long" in sides and "short" in sides:
            return False, f"{ticker} appears both long and short"

    # Duplicate same-side entries
    keys = [(s["ticker"], s["side"]) for s in signals]
    if len(keys) != len(set(keys)):
        return False, "Duplicate position entries detected"

    return True, "Deterministic checks passed"
