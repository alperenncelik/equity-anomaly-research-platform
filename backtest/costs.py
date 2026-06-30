"""
backtest/costs.py — transaction-cost model for the OFFLINE backtest (PURE).

Every simulated fill pays:
  * slippage / half-spread = notional * slippage_bps / 1e4
  * commission             = max(min_commission,
                                 shares * commission_per_share
                                 + notional * commission_bps / 1e4)

The GROSS path prices fills at the mid (cost = 0); the NET path subtracts
fill_cost() on entry AND exit of BOTH legs. Defaults model Alpaca equities
(commission-free) with a small realistic slippage. Native floats only.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    commission_per_share: float = 0.0
    commission_bps: float = 0.0
    slippage_bps: float = 5.0
    min_commission: float = 0.0

    def fill_cost(self, notional: float, shares: float) -> float:
        """Total cost (USD) of one fill of `shares` at `notional` dollars.
        Always >= 0; uses absolute magnitudes so short fills cost the same."""
        notional = abs(float(notional))
        shares = abs(float(shares))
        slippage = notional * self.slippage_bps / 1e4
        commission = max(
            self.min_commission,
            shares * self.commission_per_share + notional * self.commission_bps / 1e4,
        )
        return float(slippage + commission)

    @classmethod
    def from_settings(cls, settings) -> "CostModel":
        """Build from a Settings object (config/settings.py)."""
        return cls(
            commission_per_share=float(settings.backtest_commission_per_share),
            commission_bps=float(settings.backtest_commission_bps),
            slippage_bps=float(settings.backtest_slippage_bps),
            min_commission=float(settings.backtest_min_commission),
        )
