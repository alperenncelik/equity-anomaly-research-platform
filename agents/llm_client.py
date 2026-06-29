"""
agents/llm_client.py

Thin wrapper over LLM backends. Two modes:

  API mode   — DeepSeek cloud (OpenAI-compatible endpoint)
  Local mode — Qwen / R1 served on Spark via vLLM OpenAI-compatible API

Both use the same OpenAI SDK interface, only base_url + model differ.
Set the model per call so each agent can target the right backend.
"""

from __future__ import annotations

import logging
import os

from openai import OpenAI

log = logging.getLogger(__name__)

# ── Backend registry ──────────────────────────────────────────────────────────
# Each agent picks a backend by name. In API-only mode everything routes to
# DeepSeek; once Sparks are online, point the local ones at their vLLM ports.

_BACKENDS = {
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-reasoner",     # R1
    },
    "deepseek-chat": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",         # V3
    },
    # ── Local Spark endpoints (vLLM OpenAI-compatible) ──
    "qwen-72b": {
        "base_url": os.getenv("RESEARCH_AGENT_URL", "http://localhost:8000") + "/v1",
        "api_key_env": None,
        "model": "qwen2.5-72b-instruct",
    },
    "qwen-coder": {
        "base_url": os.getenv("QUANT_AGENT_URL", "http://localhost:8002") + "/v1",
        "api_key_env": None,
        "model": "qwen2.5-coder-32b-instruct",
    },
}


def chat(
    backend: str,
    system: str,
    user: str,
    temperature: float = 0.3,
    max_tokens: int = 2000,
    json_mode: bool = False,
) -> str:
    """
    Single-turn chat completion.

    Args:
        backend:     key from _BACKENDS (e.g. "deepseek", "qwen-72b")
        system:      system prompt
        user:        user message
        temperature: sampling temp
        max_tokens:  response cap
        json_mode:   if True, requests a JSON object response

    Returns:
        The assistant's text response (stripped).
    """
    cfg = _BACKENDS.get(backend)
    if cfg is None:
        raise ValueError(f"Unknown backend '{backend}'. Options: {list(_BACKENDS)}")

    api_key = os.getenv(cfg["api_key_env"], "") if cfg["api_key_env"] else "local-no-key"
    client = OpenAI(base_url=cfg["base_url"], api_key=api_key or "local-no-key")

    kwargs = dict(
        model=cfg["model"],
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    try:
        resp = client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content.strip()
    except Exception as e:
        log.error("[llm:%s] completion failed: %s", backend, e)
        raise
