"""peadmc/costs.py -- the ADV-based cost model for C2 (the POINT of the test).

Per side (peadmc/params.py):
    cost$ = order$ * (half_spread_bps(tier) + IMPACT_K_BPS * sqrt(participation)) / 1e4
    participation = order$ / ADV$,   ADV$ = trailing-21d median dollar volume.

A hard PARTICIPATION CAP sizes an order down so participation <= ADV_PARTICIPATION_CAP; the
capped capacity is a disclosed finding. The stress column doubles the spread AND the impact k
(SPREAD_STRESS_MULT / IMPACT_STRESS_MULT). Native floats; no IO, no settings.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from peadmc.params import (
    ADV_PARTICIPATION_CAP,
    HALF_SPREAD_BPS,
    IMPACT_K_BPS,
)


@dataclass(frozen=True)
class ADVCostModel:
    half_spread_bps: dict = None  # {tier: bps}
    impact_k_bps: float = IMPACT_K_BPS
    participation_cap: float = ADV_PARTICIPATION_CAP
    spread_mult: float = 1.0  # 2.0 in the stress column
    impact_mult: float = 1.0  # 2.0 in the stress column

    def _hs(self, tier) -> float:
        table = self.half_spread_bps or HALF_SPREAD_BPS
        # unknown tier -> the widest (most conservative) tier's spread
        return float(table.get(tier, max(table.values()))) * self.spread_mult

    def cap_notional(self, order_notional: float, adv_dollars: float | None) -> tuple[float, bool]:
        """Size the order down to the participation cap. Returns (capped_notional, binding).
        A non-positive/None ADV$ means the name is untradeable under the cap -> 0 (caller skips)."""
        order = abs(float(order_notional))
        if adv_dollars is None or adv_dollars <= 0.0:
            return 0.0, True
        cap = self.participation_cap * float(adv_dollars)
        if order > cap:
            return cap, True
        return order, False

    def fill_cost(self, order_notional: float, tier, adv_dollars: float | None) -> float:
        """One-side fill cost in dollars: half-spread + sqrt-impact on `order_notional`."""
        order = abs(float(order_notional))
        if order <= 0.0:
            return 0.0
        part = (order / float(adv_dollars)) if (adv_dollars and adv_dollars > 0.0) else 0.0
        impact_bps = self.impact_k_bps * self.impact_mult * math.sqrt(part)
        return order * (self._hs(tier) + impact_bps) / 1e4

    def participation(self, order_notional: float, adv_dollars: float | None) -> float | None:
        if not adv_dollars or adv_dollars <= 0.0:
            return None
        return abs(float(order_notional)) / float(adv_dollars)
