"""
ai/news_sentiment.py — shared news → sentiment scorer (LLM-API backend).

score_news(headlines) -> float | None makes ONE low-temperature, strict-JSON LLM
call (via agents/llm_client) and returns an overall sentiment in [-1, +1] for the
batch of recent headlines about a single ticker.

This is the "llm" sentiment backend (the VPS is too small for a resident FinBERT;
see config.settings.sentiment_backend). The score is a FEATURE the agents reason
over — framed as a separate classifier, never a sizing/risk number.

DEFENSIVE by contract: no/too-few headlines, a parse failure, a non-finite or
out-of-range value, or any backend error → None (never fabricate, never raise
into callers). The returned value is a native Python float, clamped to [-1, +1].
"""
from __future__ import annotations

import json
import logging
import math
from typing import Optional

from agents.llm_client import chat
from config.settings import get_settings

log = logging.getLogger(__name__)

SENTIMENT_BACKEND_LLM = "deepseek-chat"

_SYSTEM_PROMPT = (
    "You are a financial-news sentiment classifier. Given recent news headlines "
    "for ONE stock, judge the overall sentiment for the stock's likely near-term "
    "price impact and output a single score in the range -1 to 1 "
    "(-1 = very negative, 0 = neutral, +1 = very positive). Use ONLY the headlines "
    "provided; do not invent facts. Respond with STRICT JSON only, no prose: "
    '{"score": <number between -1 and 1>}'
)


def _headline_texts(headlines: list[dict] | None) -> list[str]:
    """Extract non-empty 'title' (optionally + short description) strings."""
    out: list[str] = []
    for h in headlines or []:
        if not isinstance(h, dict):
            continue
        title = (h.get("title") or "").strip()
        if title:
            out.append(title)
    return out


def score_news(headlines: list[dict] | None, *, chat_fn=None) -> Optional[float]:
    """Overall sentiment in [-1, +1] for a ticker's recent headlines, or None when
    it cannot be determined. `chat_fn` is injectable for tests (default: the shared
    LLM client)."""
    chat_fn = chat_fn or chat
    settings = get_settings()

    texts = _headline_texts(headlines)
    if len(texts) < max(1, settings.sentiment_min_headlines):
        return None  # insufficient evidence → unavailable, never fabricated

    texts = texts[: max(1, settings.sentiment_max_headlines)]
    user = "Headlines:\n- " + "\n- ".join(texts) + '\n\nReturn {"score": <-1..1>}.'

    try:
        raw = chat_fn(
            backend=SENTIMENT_BACKEND_LLM,
            system=_SYSTEM_PROMPT,
            user=user,
            temperature=0.0,
            max_tokens=20,
            json_mode=True,
        )
        data = json.loads(str(raw).replace("```json", "").replace("```", "").strip())
        score = float(data["score"])
    except Exception as e:  # parse / backend / type error → unavailable
        log.warning("[sentiment] scoring failed: %s", e)
        return None

    if not math.isfinite(score):
        return None
    return max(-1.0, min(1.0, score))   # clamp to the documented range
