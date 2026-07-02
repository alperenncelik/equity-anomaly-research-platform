"""
ai/providers/sentiment.py — news/sentiment feature provider (LLM backend).

Activates the `sentiment` FeatureSet slot: for each ticker in the context, fetch
recent news (MarketDataService.get_news — cached Polygon) and score it via the
shared ai.news_sentiment.score_news classifier, returning the `sentiment` block
{ticker: score in [-1, +1] | None}.

available() gates on FEATURE_SENTIMENT_ENABLED AND a ready backend. Only the
"llm" backend is wired here; "finbert" is the legacy FINBERT_URL path
(strategies/pead_strategy._get_sentiment) and is NOT yet exposed as a provider.

No fabrication: a ticker whose sentiment can't be determined maps to None; if
there are no tickers, the block is omitted entirely. Defensive — a failure for
one ticker never raises into the registry.
"""

from __future__ import annotations

import logging
from typing import Optional

from config.settings import get_settings

log = logging.getLogger(__name__)


class SentimentFeatureProvider:
    name = "sentiment_news"
    slot = "sentiment"

    #: Production source (documentation).
    SOURCE = "Polygon news headlines + LLM sentiment classifier"

    def available(self) -> bool:
        s = get_settings()
        # Enabled flag AND a backend we actually implement here ("llm").
        return bool(s.feature_sentiment_enabled) and s.sentiment_backend == "llm"

    def features_for(self, ctx: dict) -> Optional[dict]:
        ctx = ctx or {}
        tickers = _ctx_tickers(ctx)
        if not tickers:
            return None

        md = ctx.get("market_data")
        if md is None:
            from connectors.market_data import get_market_data_service

            md = get_market_data_service()

        from ai.news_sentiment import score_news

        max_headlines = get_settings().sentiment_max_headlines

        block: dict[str, Optional[float]] = {}
        for ticker in tickers:
            try:
                news = md.get_news(ticker, limit=max_headlines)
                block[ticker] = score_news(news)  # float | None, never fabricated
            except Exception as e:  # one bad ticker must not break the block
                log.warning("[sentiment] %s scoring failed: %s", ticker, e)
                block[ticker] = None
        return block or None


def _ctx_tickers(ctx: dict) -> list[str]:
    """Tickers to score: an explicit ctx['tickers'], else derived from the PEAD
    tickers and pair legs already passed in ctx. Order-preserving + de-duped."""
    if ctx.get("tickers"):
        return list(dict.fromkeys(ctx["tickers"]))
    tickers: list[str] = []
    for s in ctx.get("pead_signals") or []:
        if s.get("ticker"):
            tickers.append(s["ticker"])
    for s in ctx.get("pairs_signals") or []:
        pair = s.get("pair")
        if pair:
            tickers.extend([pair[0], pair[1]])
    return list(dict.fromkeys(tickers))
