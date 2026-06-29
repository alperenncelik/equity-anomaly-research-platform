"""
ai/providers/insider.py — insider-activity feature provider (INERT).

Intended real source: SEC Form 4 filings (EDGAR) or EODHD insider-transactions
(net insider buying/selling, cluster buys). Until that backend is wired AND its
env flag is set, available() returns False and the registry omits the insider
block — no values are fabricated.

To activate later: implement features_for() against the real backend and make
available() gate on backend readiness AND FEATURE_INSIDER_ENABLED=true.
"""
from __future__ import annotations

import os
from typing import Optional


class InsiderFeatureProvider:
    name = "insider_form4"
    slot = "insider"

    #: Intended production source (documentation only).
    SOURCE = "SEC Form 4 (EDGAR) / EODHD insider transactions"

    def available(self) -> bool:
        # No real backend implemented yet → always unavailable. When one exists,
        # return: _backend_ready() and os.getenv("FEATURE_INSIDER_ENABLED",
        # "false").lower() == "true".
        return False

    def features_for(self, ctx: dict) -> Optional[dict]:
        raise NotImplementedError(
            f"{self.name} has no backend yet (intended source: {self.SOURCE})"
        )
