"""
ai/providers/options.py — options-derived feature provider (INERT).

Intended real source: Polygon or EODHD options chains (e.g. implied volatility,
put/call skew, term structure). Until that backend is wired AND its env flag is
set, available() returns False and the registry omits the options block — no
values are fabricated.

To activate later: implement features_for() against the real backend and make
available() gate on backend readiness AND FEATURE_OPTIONS_ENABLED=true.
"""
from __future__ import annotations

import os
from typing import Optional


class OptionsFeatureProvider:
    name = "options_chain"
    slot = "options"

    #: Intended production source (documentation only).
    SOURCE = "Polygon / EODHD options chains (IV, skew, term structure)"

    def available(self) -> bool:
        # No real backend implemented yet → always unavailable. When one exists,
        # return: _backend_ready() and os.getenv("FEATURE_OPTIONS_ENABLED",
        # "false").lower() == "true".
        return False

    def features_for(self, ctx: dict) -> Optional[dict]:
        raise NotImplementedError(
            f"{self.name} has no backend yet (intended source: {self.SOURCE})"
        )
