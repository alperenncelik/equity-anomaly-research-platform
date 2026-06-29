"""
agents/research_agent.py

Research Agent — produces the morning market briefing.

In local mode this is Qwen 72B on Spark 1 (:8000).
In API mode it routes to DeepSeek V3 (deepseek-chat).

The briefing is informational context for the portfolio agent and the
human reviewer. It does NOT make trading decisions.
"""

from __future__ import annotations
import logging

from agents.llm_client import chat

log = logging.getLogger(__name__)

RESEARCH_BACKEND = "deepseek-chat"   # swap to "qwen-72b" when Spark is online

SYSTEM_PROMPT = """You are the research analyst for a small systematic hedge fund.
Produce a concise pre-market briefing in markdown. Cover, in this order:
1. Overnight global market moves (indices, rates, commodities, crypto if notable)
2. Today's key economic releases and earnings of interest
3. Any major macro or geopolitical headlines that could move US equities
4. A one-line read on overall risk sentiment

Be factual and neutral. Do NOT recommend specific trades or position sizes —
that is handled downstream. Keep it under 400 words."""


def generate_briefing(run_date: str, capital_usd: float) -> str:
    """
    Generate the market briefing for the given date.

    Args:
        run_date:    ISO date string
        capital_usd: account equity (for context only)

    Returns:
        Markdown briefing string. On failure, returns a short fallback so the
        pipeline can continue (the human reviewer still sees positions + risk).
    """
    user_prompt = (
        f"Date: {run_date}\n"
        f"Account equity: ${capital_usd:,.0f}\n\n"
        "Write today's pre-market briefing. If you do not have live data for "
        "today, summarise the most relevant standing macro conditions and flag "
        "that figures should be verified against a live feed."
    )

    try:
        briefing = chat(
            backend=RESEARCH_BACKEND,
            system=SYSTEM_PROMPT,
            user=user_prompt,
            temperature=0.4,
            max_tokens=900,
        )
        return briefing
    except Exception as e:
        log.error("[research_agent] Briefing generation failed: %s", e)
        return (
            f"⚠️ Research briefing unavailable for {run_date} (LLM error: {e}). "
            "Proceeding with strategy signals and risk checks only."
        )
