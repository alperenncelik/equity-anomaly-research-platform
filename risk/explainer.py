"""
risk/explainer.py

Risk Explainer — turns a list of rule-engine violations into a short,
human-readable explanation for the Telegram message.

Backend: R1 Distill 14B on Spark 2 (:8003). In API mode → DeepSeek V3.

IMPORTANT: This module NEVER decides anything. The rule engine
(risk/rule_engine.py) has already made the pass/fail decision. This only
explains *why* in plain English. If the LLM is unavailable, it falls back
to simply joining the raw violation strings.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agents.llm_client import chat

if TYPE_CHECKING:
    from graph.state import PortfolioSignal

log = logging.getLogger(__name__)

EXPLAINER_BACKEND = "deepseek-chat"  # swap to a local R1-distill endpoint when online

SYSTEM_PROMPT = """You explain risk-limit breaches to a trader in plain English.
You are given a list of violations and the proposed positions. Write 1-2 short
sentences explaining what went wrong and what the trader should consider. Do NOT
make the trading decision — only explain. Be concise and direct."""


def explain_violations(
    violations: list[str],
    portfolio_signals: list["PortfolioSignal"],
) -> str:
    """
    Produce a one-or-two-sentence explanation of why risk checks failed.

    Args:
        violations:        raw violation strings from the rule engine
        portfolio_signals: the positions that triggered them

    Returns:
        A short explanation string. Falls back to joined violations on error.
    """
    if not violations:
        return "No violations."

    positions_summary = (
        "\n".join(
            f'  {s["side"]} {s["ticker"]} ${s["size_usd"]:,.0f} [{s["strategy"]}]'
            for s in portfolio_signals
        )
        or "  (no positions)"
    )

    user_prompt = (
        "Violations:\n" + "\n".join(f"  - {v}" for v in violations) + "\n\n"
        f"Proposed positions:\n{positions_summary}"
    )

    try:
        return chat(
            backend=EXPLAINER_BACKEND,
            system=SYSTEM_PROMPT,
            user=user_prompt,
            temperature=0.3,
            max_tokens=200,
        )
    except Exception as e:
        log.warning("[explainer] LLM unavailable (%s) — returning raw violations", e)
        return "; ".join(violations)
