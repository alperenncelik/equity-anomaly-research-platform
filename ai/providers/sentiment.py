"""
ai/providers/sentiment.py — news/transcript sentiment feature provider (INERT).

Intended real source: Polygon news headlines + FinBERT scoring (the FinBERT
endpoint already referenced by strategies/pead_strategy.py). Until that backend
is wired AND its env flag is set, available() returns False and the registry
omits the sentiment block entirely — no values are fabricated.

To activate later: implement features_for() against the real backend and make
available() gate on backend readiness AND FEATURE_SENTIMENT_ENABLED=true.
"""
from __future__ import annotations

import os
from typing import Optional


class SentimentFeatureProvider:
    name = "sentiment_finbert"
    slot = "sentiment"

    #: Intended production source (documentation only).
    SOURCE = "Polygon news headlines + FinBERT sentiment"

    def available(self) -> bool:
        # No real backend implemented yet → always unavailable. When one exists,
        # return: _backend_ready() and os.getenv("FEATURE_SENTIMENT_ENABLED",
        # "false").lower() == "true".
        return False

    def features_for(self, ctx: dict) -> Optional[dict]:
        # Never invoked while available() is False; raise rather than fabricate.
        raise NotImplementedError(
            f"{self.name} has no backend yet (intended source: {self.SOURCE})"
        )
